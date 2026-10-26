# Test footage sources

All test footage comes from Wikimedia Commons, where each file page states its licence. Only files marked
**CC0** or **Public domain** were used. The public-domain items are works of US federal agencies (NPS, BLM),
which are not subject to copyright under 17 U.S.C. §105, or were dedicated to the public domain by their author.

Downloaded 2026-10-26. The licence was checked on each file page via the Commons API (`extmetadata.LicenseShortName`).
The files themselves are not committed (see `.gitignore`); `samples/raw/manifest.json` has the exact URLs.

| File | Licence | Author / source | Size | Length | Commons page |
|---|---|---|---|---|---|
| Delaneys_Falls.webm | CC0 | Psypherium | 3840×2160 | 41s | [link](https://commons.wikimedia.org/wiki/File:Delaneys_Falls.webm) |
| Fort_Kochi_Beach.webm | CC0 | SarthakSingh2904 | 1080×1920 | 13s | [link](https://commons.wikimedia.org/wiki/File:Fort_Kochi_Beach.webm) |
| Santa_Rosa_and_San_Jacinto_Mountains_National_Monument_29552.webm | Public domain | blmcalifornia | 1920×1080 | 10s | [link](https://commons.wikimedia.org/wiki/File:Santa_Rosa_and_San_Jacinto_Mountains_National_Monument_(29552839442).webm) |
| Santa_Rosa_and_San_Jacinto_Mountains_National_Monument_29663.webm | Public domain | blmcalifornia | 1920×1080 | 4s | [link](https://commons.wikimedia.org/wiki/File:Santa_Rosa_and_San_Jacinto_Mountains_National_Monument_(29663937395).webm) |
| Sunset_on_Eiffel_Tower_in_Paris_Vimeo.webm | CC0 | Mythomen | 3840×2026 | 15s | [link](https://commons.wikimedia.org/wiki/File:Sunset_on_Eiffel_Tower_in_Paris_-_Vimeo.webm) |
| Timelapse_Joshua_Tree_Clouds_and_Sunset_Near_West_Entrance.webm | Public domain | [1] | 1920×1080 | 15s | [link](https://commons.wikimedia.org/wiki/File:Timelapse_Joshua_Tree_Clouds_and_Sunset_Near_West_Entrance.webm) |
| Altocumulus_in_sunset_Galley_Common_2_Jan_2022.webm | Public domain | Rubbish computer | 1920×1080 | 19s | [link](https://commons.wikimedia.org/wiki/File:Altocumulus_in_sunset_Galley_Common_2_Jan_2022.webm) |
| Grand_Canyon_National_Park_timelapse_from_Yaki_Point.webm | Public domain | Grand Canyon National Park Service | 1280×720 | 45s | [link](https://commons.wikimedia.org/wiki/File:Grand_Canyon_National_Park_timelapse_from_Yaki_Point.webm) |
| Interview_with_a_Teacher_Glen_Caruso.webm | CC0 | Chase Bohannon, Glen Caruso | 1920×1080 | 396s | [link](https://commons.wikimedia.org/wiki/File:Interview_with_a_Teacher_-_Glen_Caruso.webm) |
| Market_Street_Fremantle.ogv | CC0 | Evad37 | 1280×720 | 66s | [link](https://commons.wikimedia.org/wiki/File:Market_Street,_Fremantle.ogv) |
| Mt_Nimrod_Scenic_Reserve_Waterfall_on_Nimrod_Stream_video.webm | CC0 | David Nind | 1080×1920 | 12s | [link](https://commons.wikimedia.org/wiki/File:Mt_Nimrod_Scenic_Reserve_-_Waterfall_on_Nimrod_Stream_(video).webm) |
| Steens_Mountain_East_Side_33900331335.webm | Public domain | BLM Oregon &amp; Washington | 1920×1080 | 8s | [link](https://commons.wikimedia.org/wiki/File:Steens_Mountain,_East_Side_(33900331335).webm) |

## Music

The three bundled tracks in `assets/music/` (Sunny Drive, Lazy Afternoon, First Light) were synthesised from scratch
by `scripts/make_demo_music.py` for this project. They contain no third-party samples or recordings and are free to use.

## Not used

- Several archive.org items tagged CC0 were rejected: the tags are user-applied and clearly wrong for some items
  (commercial TV series and studio films). They are not reliable evidence of a free licence.
