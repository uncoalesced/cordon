// Engineered by uncoalesced
//! `cordon-sampler <root_pid> <kids_since>`: the process-tree read behind TreeSampler.sample_once.
//!
//! Every line on stdin asks for one tick; the answer is one JSON line on stdout:
//! `{"procs": [{"pid", "ppid", "created", "rss", "private", "cpu_s", "name"?, "cmd"?}]}`
//! with the root first. `name`/`cmd` come once per (pid, created), only for processes born at or
//! after kids_since (what procs.jsonl records). EOF on stdin ends the process.
//!
//! Windows: the same calls psutil makes (GetProcessTimes, GetProcessMemoryInfo -> WorkingSetSize
//! and PrivateUsage), but the parent map is incremental. psutil rebuilds it every tick from a
//! Toolhelp snapshot (~11 ms with 360 processes; one NtQuerySystemInformation is ~6 ms of kernel
//! time). Here a tick is one EnumProcesses plus an open for pids not seen before; each open handle
//! is kept, which also stops Windows from recycling that pid while it is cached.
//! Other OSes exit 2 and Python keeps sampling with psutil.

// Off Windows only the stub `run` is built; the shared tree/JSON code is still compiled and tested.
#![cfg_attr(not(windows), allow(dead_code, unused_imports))]

use std::collections::{HashMap, HashSet};
use std::io::{self, BufRead, Write};

#[derive(Debug, Clone, Default, PartialEq)]
struct Proc {
    pid: u32,
    ppid: u32,
    created: f64,
    rss: u64,
    private: u64,
    cpu_s: f64,
}

/// Root plus every descendant, the way psutil.Process.children(recursive=True) walks it: a child
/// counts only if it was born at or after the root (an older one holds a recycled ppid).
fn tree(table: &[Proc], root: u32) -> Vec<Proc> {
    let Some(root_proc) = table.iter().find(|p| p.pid == root) else {
        return Vec::new();
    };
    let mut kids: HashMap<u32, Vec<&Proc>> = HashMap::new();
    for p in table {
        if p.pid != p.ppid {
            kids.entry(p.ppid).or_default().push(p);
        }
    }
    let mut out = vec![root_proc.clone()];
    let mut seen = HashSet::from([root]);
    let mut stack = vec![root];
    while let Some(pid) = stack.pop() {
        for &child in kids.get(&pid).map(Vec::as_slice).unwrap_or(&[]) {
            if child.created >= root_proc.created && seen.insert(child.pid) {
                out.push(child.clone());
                stack.push(child.pid);
            }
        }
    }
    out
}

/// One JSON line. `details(pid)` -> (name, argv) is asked once per new kid.
fn tick_json(
    procs: &[Proc],
    root: u32,
    kids_since: f64,
    known: &mut HashSet<(u32, u64)>,
    details: impl Fn(u32) -> (String, Vec<String>),
) -> String {
    let mut live = HashSet::new();
    let rows: Vec<serde_json::Value> = procs
        .iter()
        .map(|p| {
            let key = (p.pid, p.created.to_bits());
            live.insert(key);
            let mut row = serde_json::json!({
                "pid": p.pid, "ppid": p.ppid, "created": p.created,
                "rss": p.rss, "private": p.private, "cpu_s": p.cpu_s,
            });
            if p.pid != root && p.created >= kids_since && known.insert(key) {
                let (name, cmd) = details(p.pid);
                row["name"] = name.into();
                row["cmd"] = cmd.into();
            }
            row
        })
        .collect();
    known.retain(|k| live.contains(k));
    serde_json::json!({ "procs": rows }).to_string()
}

#[cfg(windows)]
mod win {
    use super::Proc;
    use std::collections::{HashMap, HashSet};
    use std::ffi::c_void;

    const PROCESS_QUERY_LIMITED_INFORMATION: u32 = 0x1000;
    const PROCESS_BASIC_INFORMATION_CLASS: u32 = 0;
    const PROCESS_COMMAND_LINE_INFORMATION: u32 = 60;
    // FILETIME (100 ns since 1601) -> unix seconds the way psutil does it (integer shift, then
    // one division), so `created` is bit-identical to psutil.Process.create_time().
    const EPOCH_DIFF_TICKS: u64 = 116_444_736_000_000_000;
    const TICKS_PER_S: f64 = 10_000_000.0;

    #[repr(C)]
    struct UnicodeString {
        length: u16,
        maximum_length: u16,
        buffer: *const u16,
    }

    #[repr(C)]
    #[derive(Default)]
    struct ProcessBasicInformation {
        exit_status: isize,
        peb_base_address: usize,
        affinity_mask: usize,
        base_priority: isize,
        unique_process_id: usize,
        inherited_from_unique_process_id: usize,
    }

    #[repr(C)]
    #[derive(Default)]
    struct ProcessMemoryCountersEx {
        cb: u32,
        page_fault_count: u32,
        peak_working_set_size: usize,
        working_set_size: usize,
        quota_peak_paged_pool_usage: usize,
        quota_paged_pool_usage: usize,
        quota_peak_non_paged_pool_usage: usize,
        quota_non_paged_pool_usage: usize,
        pagefile_usage: usize,
        peak_pagefile_usage: usize,
        private_usage: usize,
    }

    #[link(name = "ntdll")]
    extern "system" {
        fn NtQueryInformationProcess(
            h: isize,
            class: u32,
            buf: *mut c_void,
            len: u32,
            ret: *mut u32,
        ) -> i32;
    }
    #[link(name = "kernel32")]
    extern "system" {
        fn OpenProcess(access: u32, inherit: i32, pid: u32) -> isize;
        fn CloseHandle(h: isize) -> i32;
        fn LocalFree(p: *mut c_void) -> *mut c_void;
        fn K32EnumProcesses(pids: *mut u32, bytes: u32, needed: *mut u32) -> i32;
        fn K32GetProcessMemoryInfo(h: isize, c: *mut ProcessMemoryCountersEx, cb: u32) -> i32;
        fn GetProcessTimes(h: isize, c: *mut u64, e: *mut u64, k: *mut u64, u: *mut u64) -> i32;
        fn QueryFullProcessImageNameW(h: isize, flags: u32, buf: *mut u16, size: *mut u32) -> i32;
    }
    #[link(name = "shell32")]
    extern "system" {
        fn CommandLineToArgvW(cmd: *const u16, argc: *mut i32) -> *mut *mut u16;
    }

    struct Entry {
        handle: isize,
        ppid: u32,
        created: f64,
    }

    /// pid -> (open handle, ppid, created) for every process this user can open.
    #[derive(Default)]
    pub struct Table {
        cache: HashMap<u32, Entry>,
        pids: Vec<u32>,
    }

    impl Drop for Table {
        fn drop(&mut self) {
            for e in self.cache.values() {
                // SAFETY: each cached handle came from OpenProcess and is closed once.
                unsafe { CloseHandle(e.handle) };
            }
        }
    }

    fn times(h: isize) -> Option<(f64, f64)> {
        let (mut c, mut e, mut k, mut u) = (0u64, 0u64, 0u64, 0u64);
        // SAFETY: four valid out-pointers to FILETIME-sized u64s.
        if unsafe { GetProcessTimes(h, &mut c, &mut e, &mut k, &mut u) } == 0 {
            return None;
        }
        Some((
            c.saturating_sub(EPOCH_DIFF_TICKS) as f64 / TICKS_PER_S,
            (u + k) as f64 / TICKS_PER_S,
        ))
    }

    fn wide(ptr: *const u16, len: usize) -> String {
        if ptr.is_null() {
            return String::new();
        }
        // SAFETY: callers pass a buffer they own that holds at least `len` u16s.
        String::from_utf16_lossy(unsafe { std::slice::from_raw_parts(ptr, len) })
    }

    fn open(pid: u32) -> Option<Entry> {
        // SAFETY: plain Win32 calls on a handle we own; closed on every failure path.
        unsafe {
            let h = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, 0, pid);
            if h == 0 {
                return None;
            }
            let mut info = ProcessBasicInformation::default();
            let status = NtQueryInformationProcess(
                h,
                PROCESS_BASIC_INFORMATION_CLASS,
                (&mut info as *mut ProcessBasicInformation).cast(),
                std::mem::size_of::<ProcessBasicInformation>() as u32,
                std::ptr::null_mut(),
            );
            match (status >= 0, times(h)) {
                (true, Some((created, _))) => Some(Entry {
                    handle: h,
                    ppid: info.inherited_from_unique_process_id as u32,
                    created,
                }),
                _ => {
                    CloseHandle(h);
                    None
                }
            }
        }
    }

    impl Table {
        /// Every openable process with pid, ppid and created (usage fields zero).
        pub fn refresh(&mut self) -> Vec<Proc> {
            loop {
                let cap = self.pids.len().max(1024);
                self.pids.resize(cap, 0);
                let mut needed = 0u32;
                // SAFETY: pids holds `cap` u32s; EnumProcesses writes at most that many bytes.
                let ok = unsafe {
                    K32EnumProcesses(self.pids.as_mut_ptr(), (cap * 4) as u32, &mut needed)
                };
                if ok == 0 {
                    self.pids.clear();
                    break;
                }
                let n = needed as usize / 4;
                if n < cap {
                    self.pids.truncate(n);
                    break;
                }
                self.pids.resize(cap * 2, 0); // full buffer: may have been cut short
            }
            let live: HashSet<u32> = self.pids.iter().copied().collect();
            // A process that exited leaves the list; until we close its handle, its pid cannot be
            // reused, so a cached pid always means the same process.
            self.cache.retain(|pid, e| {
                let keep = live.contains(pid);
                if !keep {
                    // SAFETY: handle from OpenProcess, removed from the cache right here.
                    unsafe { CloseHandle(e.handle) };
                }
                keep
            });
            for &pid in &self.pids {
                // shortcut: pids we cannot open (system, protected) are retried every tick; that
                // is ~2 us each and none of them can be inside an agent's tree.
                if pid != 0 && !self.cache.contains_key(&pid) {
                    if let Some(e) = open(pid) {
                        self.cache.insert(pid, e);
                    }
                }
            }
            self.cache
                .iter()
                .map(|(&pid, e)| Proc {
                    pid,
                    ppid: e.ppid,
                    created: e.created,
                    ..Proc::default()
                })
                .collect()
        }

        /// rss, private and CPU seconds of a cached process; false if it cannot be read now.
        pub fn usage(&self, p: &mut Proc) -> bool {
            let Some(e) = self.cache.get(&p.pid) else {
                return false;
            };
            let mut mem = ProcessMemoryCountersEx {
                cb: std::mem::size_of::<ProcessMemoryCountersEx>() as u32,
                ..Default::default()
            };
            // SAFETY: mem is a PROCESS_MEMORY_COUNTERS_EX with cb set to its size.
            if unsafe { K32GetProcessMemoryInfo(e.handle, &mut mem, mem.cb) } == 0 {
                return false;
            }
            let Some((_, cpu_s)) = times(e.handle) else {
                return false;
            };
            p.rss = mem.working_set_size as u64;
            p.private = mem.private_usage as u64;
            p.cpu_s = cpu_s;
            true
        }

        /// (image file name, argv split as psutil splits it with CommandLineToArgvW).
        pub fn details(&self, pid: u32) -> (String, Vec<String>) {
            let Some(e) = self.cache.get(&pid) else {
                return (String::new(), Vec::new());
            };
            (image_name(e.handle), cmdline(e.handle).unwrap_or_default())
        }
    }

    fn image_name(h: isize) -> String {
        let mut buf = vec![0u16; 1024];
        let mut size = buf.len() as u32;
        // SAFETY: buf holds `size` u16s; the call writes at most that many and updates size.
        if unsafe { QueryFullProcessImageNameW(h, 0, buf.as_mut_ptr(), &mut size) } == 0 {
            return String::new();
        }
        let path = wide(buf.as_ptr(), size as usize);
        path.rsplit('\\').next().unwrap_or_default().to_string()
    }

    fn cmdline(h: isize) -> Option<Vec<String>> {
        // SAFETY: buffers we own; the LocalAlloc'd argv block is freed below.
        unsafe {
            let mut buf = vec![0u64; 512];
            let mut needed = 0u32;
            let mut status = NtQueryInformationProcess(
                h,
                PROCESS_COMMAND_LINE_INFORMATION,
                buf.as_mut_ptr().cast(),
                (buf.len() * 8) as u32,
                &mut needed,
            );
            if status < 0 && needed as usize > buf.len() * 8 {
                buf.resize(needed as usize / 8 + 1, 0);
                status = NtQueryInformationProcess(
                    h,
                    PROCESS_COMMAND_LINE_INFORMATION,
                    buf.as_mut_ptr().cast(),
                    (buf.len() * 8) as u32,
                    &mut needed,
                );
            }
            if status < 0 {
                return None;
            }
            let us = &*buf.as_ptr().cast::<UnicodeString>();
            let mut line: Vec<u16> =
                std::slice::from_raw_parts(us.buffer, us.length as usize / 2).to_vec();
            if line.is_empty() {
                return Some(Vec::new());
            }
            line.push(0);
            let mut argc = 0i32;
            let argv = CommandLineToArgvW(line.as_ptr(), &mut argc);
            if argv.is_null() {
                return None;
            }
            let args = (0..argc as usize)
                .map(|i| {
                    let p = *argv.add(i);
                    let n = (0..).take_while(|&k| *p.add(k) != 0).count();
                    wide(p, n)
                })
                .collect();
            LocalFree(argv.cast());
            Some(args)
        }
    }
}

fn main() {
    let argv: Vec<String> = std::env::args().skip(1).collect();
    let root: u32 = argv.first().and_then(|a| a.parse().ok()).unwrap_or(0);
    let kids_since: f64 = argv.get(1).and_then(|a| a.parse().ok()).unwrap_or(0.0);
    if root == 0 {
        eprintln!("usage: cordon-sampler <root_pid> <kids_since>");
        std::process::exit(2);
    }
    run(root, kids_since);
}

#[cfg(windows)]
fn run(root: u32, kids_since: f64) {
    let mut table = win::Table::default();
    let mut known = HashSet::new();
    let stdin = io::stdin();
    let mut out = io::stdout().lock();
    for line in stdin.lock().lines() {
        if line.is_err() {
            break;
        }
        let mut procs = tree(&table.refresh(), root);
        // An exited (or unreadable) process drops out, as psutil's NoSuchProcess does.
        procs.retain_mut(|p| table.usage(p));
        let json = tick_json(&procs, root, kids_since, &mut known, |pid| {
            table.details(pid)
        });
        if writeln!(out, "{json}").and_then(|_| out.flush()).is_err() {
            break;
        }
    }
}

#[cfg(not(windows))]
fn run(_root: u32, _kids_since: f64) {
    // shortcut: Windows only, the bake-off platform; add /proc and libproc readers to ship there.
    eprintln!("cordon-sampler: unsupported platform, use the psutil sampler");
    std::process::exit(2);
}

#[cfg(test)]
mod tests {
    use super::*;

    fn p(pid: u32, ppid: u32, created: f64) -> Proc {
        Proc {
            pid,
            ppid,
            created,
            ..Proc::default()
        }
    }

    #[test]
    fn tree_walks_descendants_and_drops_recycled_ppids() {
        let table = vec![
            p(1, 0, 0.0),
            p(10, 1, 100.0),  // root
            p(11, 10, 101.0), // child
            p(12, 11, 102.0), // grandchild
            p(13, 10, 50.0),  // older than root: its ppid 10 was a previous process
            p(14, 13, 103.0), // under the stale one: unreachable, as in psutil
            p(20, 1, 104.0),  // unrelated
        ];
        let mut pids: Vec<u32> = tree(&table, 10).iter().map(|p| p.pid).collect();
        assert_eq!(pids[0], 10);
        pids.sort();
        assert_eq!(pids, vec![10, 11, 12]);
        assert!(tree(&table, 99).is_empty());
    }

    #[test]
    fn tree_survives_a_ppid_cycle() {
        let table = vec![p(10, 11, 100.0), p(11, 10, 100.0)];
        assert_eq!(tree(&table, 10).len(), 2);
    }

    #[test]
    fn name_and_cmd_once_per_new_kid() {
        let procs = tree(&[p(10, 1, 100.0), p(11, 10, 200.0), p(12, 10, 150.0)], 10);
        let mut known = HashSet::new();
        let details = |pid: u32| (format!("n{pid}"), vec![format!("c{pid}")]);
        let first: serde_json::Value =
            serde_json::from_str(&tick_json(&procs, 10, 160.0, &mut known, details)).unwrap();
        let rows = first["procs"].as_array().unwrap();
        assert_eq!(rows.len(), 3);
        let by_pid = |pid: u64| rows.iter().find(|r| r["pid"] == pid).unwrap().clone();
        assert!(by_pid(10).get("cmd").is_none()); // root
        assert!(by_pid(12).get("cmd").is_none()); // born before kids_since
        assert_eq!(by_pid(11)["cmd"][0], "c11");
        assert_eq!(by_pid(11)["name"], "n11");
        let second: serde_json::Value =
            serde_json::from_str(&tick_json(&procs, 10, 160.0, &mut known, details)).unwrap();
        let rows = second["procs"].as_array().unwrap();
        assert!(rows.iter().all(|r| r.get("cmd").is_none()));
    }

    #[cfg(windows)]
    #[test]
    fn table_sees_this_process_and_its_child() {
        let mut child = std::process::Command::new("cmd")
            .args(["/c", "ping", "-n", "3", "127.0.0.1"])
            .stdout(std::process::Stdio::null())
            .spawn()
            .unwrap();
        let mut table = win::Table::default();
        let me = std::process::id();
        let mut procs = tree(&table.refresh(), me);
        assert!(procs.iter().any(|p| p.pid == child.id()));
        assert!(procs.iter_mut().all(|p| table.usage(p)));
        let mine = &procs[0];
        assert!(mine.rss > 0 && mine.private > 0 && mine.created > 1.6e9);
        let (name, argv) = table.details(me);
        assert!(name.starts_with("cordon_sampler") && name.ends_with(".exe"));
        assert!(argv[0].contains("cordon_sampler"));
        child.kill().ok();
        child.wait().ok();
    }
}
