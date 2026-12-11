// The free tools at /tools/<slug> (prompt 05, 5.3). One rule-engine edit each, no AI, no sign-up. The server's list
// is backend/app/api/tools.py; keep the slugs in step (and in public/sitemap.xml).
export type FreeTool = { slug: string; short: string; title: string; lead: string; description: string; does: string; needs: string };

export const FREE_TOOLS: FreeTool[] = [
  {
    slug: "add-captions", short: "Add captions",
    title: "Add captions to a video, free.",
    lead: "Drop in a clip where someone talks. You get it back with word-by-word captions burned in, timed to the speech.",
    description: "Free online tool: add word-by-word captions to a short video. No sign-up, ready in about a minute.",
    does: "Transcribes the speech and burns in captions", needs: "a clip with talking in it",
  },
  {
    slug: "remove-silence", short: "Remove silence",
    title: "Cut the silences out of a video, free.",
    lead: "The pauses, dead air and long breaths come out. What's left is tight, without you scrubbing through the timeline.",
    description: "Free online tool: remove silences and pauses from a short video automatically. No sign-up.",
    does: "Finds the pauses in the speech and cuts them", needs: "a clip with talking in it",
  },
  {
    slug: "vertical-video", short: "Make it vertical",
    title: "Turn a wide video vertical, free.",
    lead: "16:9 in, 9:16 out for TikTok, Shorts and Reels. The frame follows the subject instead of cropping the middle.",
    description: "Free online tool: convert a landscape video to vertical 9:16, following the subject. No sign-up.",
    does: "Reframes to 9:16 around the subject", needs: "any clip",
  },
  {
    slug: "fix-audio-loudness", short: "Fix audio loudness",
    title: "Fix a video that's too quiet, free.",
    lead: "Evens out the sound and sets it to −14 LUFS, the level YouTube, TikTok and Instagram expect.",
    description: "Free online tool: normalise a video's audio loudness to −14 LUFS for social platforms. No sign-up.",
    does: "Sets the loudness to −14 LUFS", needs: "a clip with sound",
  },
];

export const toolBySlug = (slug: string) => FREE_TOOLS.find((t) => t.slug === slug);
