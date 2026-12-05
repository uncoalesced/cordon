# L6 rebrand gates

CHECK: owner picked a mark from 3 candidates (assets/candidates/contact-sheet.png)
EXPECT: one choice recorded
EVIDENCE: owner chose A, "stanchion C" (rope sector + five posts). B (clean C) and C (posts + rope) kept in assets/candidates/.

CHECK: final files exist with correct dimensions (PIL-measured)
EXPECT: mark 512, banner 1200x300, social-preview 1280x640, X 1500x500, LinkedIn 1584x396
EVIDENCE:
  assets/mark.svg 906 B | mark.png 13237 B 512x512
  assets/mark-transparent.svg 857 B | mark-transparent.png 13980 B 512x512
  assets/mark-light.svg 906 B
  assets/favicon.svg 904 B | favicon.ico 2723 B (16/32/48)
  assets/banner.svg 54990 B | banner.png 20413 B 1200x300
  assets/social-preview.png 32136 B 1280x640 (< 1 MB GitHub limit)
  assets/social/x-header.svg 98711 B | x-header.png 30135 B 1500x500
  assets/social/linkedin-banner.svg 85814 B | linkedin-banner.png 27031 B 1584x396

CHECK: grep -lE "stroke|Gradient|<text" assets/*.svg assets/social/*.svg
EXPECT: no matches (flat fills, text outlined to paths)
EVIDENCE: no output, rc=1

CHECK: grep -niE "ebpf|sched_ext|f5c400|0d0d10|hazard|arial" docs/design-language.md assets/*.svg assets/social/*.svg
EXPECT: no matches (old palette, old type and eBPF claim are gone)
EVIDENCE: no output, rc=1

CHECK: README.md and Python untouched
EXPECT: git diff names only assets/, docs/design-language.md, gates/
EVIDENCE: see commit file list; badge change shipped as snippet in assets/README-badges.md

Generator: E:\uncoalescedDZN\CordonDZN\make_cordon_v2.py (--final A), outside the repo.
