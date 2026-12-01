# Design language

Cordon is part of the uncoalesced system. It uses the shared tokens
(`uncoalescedDZN/Branding/tokens.json`) with Sandy Brown as its accent hue. The mark is a
stanchion C: a rope sector held by five posts. It shows what the project does, which is to draw a
boundary around an agent's tool calls and measure what crosses it.

## Palette

| Token | Hex | Use |
|---|---|---|
| graphite | `#333333` | Ground for the mark, banners and badge labels |
| porcelain | `#FDFFFC` | Ground for the light mark |
| sandyBrown (base) | `#F19143` | Accent: mark, wordmark, tagline, badge fill |
| sandyBrown (shade) | `#AE703D` | Mark on light grounds; advisory/partial badge state |
| sandyBrown (tint) | `#F5B884` | Reserved, unused for now |
| muted | `#9A9B99` | Secondary text (repo URL) |

`mark-light.svg` uses the shade rather than the base. Sandy Brown on porcelain is about 2.4:1
contrast. The shade is about 4:1.

## Type

JetBrains Mono, lowercase throughout. The wordmark "cordon" is weight 600 with -2% tracking.
Everything else is weight 400. All text in committed SVGs is outlined to paths, so rendering does
not depend on a font surviving GitHub's SVG sanitizer.

Tagline: "per-tool-call resource tracking and limits for ai coding agents". It does not claim
kernel-level scheduling, because nothing like that is in the repo.

## Mark construction

512 grid. The rope is an annulus sector, radius 150, band 60, from 45 to 315 degrees. There are
five posts at 45, 112.5, 180, 247.5 and 315 degrees: rotated rounded squares of side 104 with
corner radius 12%. The mark uses flat fills only, with no strokes and no gradients. At 16 px it
merges into a solid C, which is intended.

## Assets

| File | Size | Use |
|---|---|---|
| `assets/mark.svg` / `mark.png` | 512 | Sandy on graphite; avatar |
| `assets/mark-transparent.svg` / `.png` | 512 | Sandy, no ground |
| `assets/mark-light.svg` | 512 | Shade on porcelain |
| `assets/favicon.svg` / `favicon.ico` | 32; 16/32/48 | Favicon |
| `assets/banner.svg` / `banner.png` | 1200x300 | README header |
| `assets/social-preview.png` | 1280x640 | GitHub social preview (upload by hand: Settings, General) |
| `assets/social/x-header.*` | 1500x500 | X header |
| `assets/social/linkedin-banner.*` | 1584x396 | LinkedIn banner |
| `assets/candidates/` | - | The three candidates and the contact sheet the mark was chosen from |

Generator: `uncoalescedDZN/CordonDZN/make_cordon_v2.py --final A`, which renders PNGs with
headless Chrome. To change anything, rebuild with the generator instead of hand-editing the
outputs.

## Badges

shields.io static badges, `style=flat-square`, `labelColor=333333`, `color=F19143`. The advisory
or partial state uses `AE703D`. The GitHub Actions CI badge can't be recoloured and is left as it
is. See `assets/README-badges.md` for the README block.

## Repo metadata

Topics: `cgroups` `cgroup-v2` `job-objects` `resource-management` `ai-agents` `agentic-ai`
`observability` `claude-code` `psutil` `psi`

Description:

> Per-tool-call CPU/memory measurement and limits for AI coding agents: cgroup v2 on Linux, Job
> Objects on Windows, advisory on macOS.
