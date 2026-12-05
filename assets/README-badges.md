# README badge recolour (for a later leaf to apply)

L6 only touches assets, so it leaves `README.md` alone. To apply this change, replace README lines 8-12, the
five shields.io badges, with the block below. The CI badge on line 7 is GitHub-rendered and stays
as it is.

Mapping: `f5c400` (amber) -> `F19143` (Sandy Brown), `0d0d10` (black) -> `333333` (graphite),
`9a5b00` (dim amber, the "limits" badge) -> `AE703D` (Sandy Brown shade). The "grounded in"
badge keeps its inverted pairing: graphite message on a Sandy Brown label.

```html
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-F19143?style=flat-square&labelColor=333333" alt="License: MIT"></a>
  <img src="https://img.shields.io/badge/python-3.11%2B-F19143?style=flat-square&labelColor=333333" alt="Python 3.11+">
  <img src="https://img.shields.io/badge/measurement-linux%20%7C%20macOS%20%7C%20windows-F19143?style=flat-square&labelColor=333333" alt="Measurement: Linux, macOS, Windows">
  <img src="https://img.shields.io/badge/limits-linux%20cgroup%20v2%20%7C%20windows%20job%20objects%20%7C%20macOS%20advisory-AE703D?style=flat-square&labelColor=333333" alt="Limits: Linux cgroup v2, Windows Job Objects, macOS advisory">
  <a href="docs/stage1-design.md"><img src="https://img.shields.io/badge/grounded%20in-AgentCgroup%20%2F%20AgentSight-333333?style=flat-square&labelColor=F19143" alt="Grounded in AgentCgroup / AgentSight"></a>
```

The banner `<img>` on README line 2 needs no change. `assets/banner.svg` keeps its path (now 1200x300,
text outlined), `width="720"` still fits, and the alt text is still accurate.
