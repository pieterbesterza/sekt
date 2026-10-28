/** The /for/<slug> pages: one audience each, the same honest product facts, a prompt they'd actually type. */
export type UseCase = {
  slug: string;
  short: string; // footer link text
  title: string; // <title> and the h1
  lead: string; // the sentence under the h1
  description: string; // meta description
  points: [string, string][];
  prompt: string; // prefilled in "try a prompt"
  video: "city" | "gym"; // which real SEKT edit the page shows
};

export const USE_CASES: UseCase[] = [
  {
    slug: "real-estate", short: "Real estate", video: "city",
    title: "Listing videos in minutes.",
    lead: "Film a walkthrough on your phone. SEKT cuts the best rooms into a vertical tour with music and captions, ready for Reels, TikTok and the listing.",
    description: "AI video editor for real estate agents: turn phone walkthroughs into vertical listing tours with music and captions in minutes.",
    points: [
      ["Opens on the best room", "SEKT watches every clip and leads with the sharpest, brightest shot so people keep watching."],
      ["Drops the shaky bits", "Blurry, dark and shaky moments are left out. You get the steady, well-lit ones."],
      ["Your text on screen", "Ask for a title with the address, the price or the open-house date and it's added."],
    ],
    prompt: "45-second vertical property tour, best rooms first, calm music, a title with the address",
  },
  {
    slug: "fitness", short: "Fitness", video: "gym",
    title: "Gym clips to Reels, fast.",
    lead: "Prop your phone up, train, and drop the clips in. SEKT picks the best reps and cuts them to the beat.",
    description: "AI video editor for gyms, coaches and fitness creators: turn raw training clips into vertical Reels and TikToks cut to the beat.",
    points: [
      ["Finds the best reps", "It skips the setup and the walking around, and keeps the moments worth posting."],
      ["Cut on the beat", "Royalty-free tracks or your own, with every cut landing on the music."],
      ["Framed for vertical", "Wide clips are reframed to 9:16 and follow you around the frame."],
    ],
    prompt: "30-second vertical workout reel, best reps only, upbeat music on the beat",
  },
  {
    slug: "travel", short: "Travel", video: "city",
    title: "Your trip, cut like a film.",
    lead: "Hundreds of clips from a trip, one short video worth posting. Describe the mood and SEKT does the cutting.",
    description: "AI video editor for travel videos: turn a trip's worth of phone clips into a cinematic vlog or vertical Reel in minutes.",
    points: [
      ["Best moments, in order", "It keeps the story of the trip and opens on the shot that makes people stop."],
      ["A look that fits", "Cinematic, warm, golden or film colour in one sentence, on every clip at once."],
      ["Every format", "A widescreen vlog for YouTube and a vertical cut for Reels from the same clips."],
    ],
    prompt: "1-minute travel vlog, best moments in order, cinematic colour, chill music",
  },
  {
    slug: "restaurants", short: "Restaurants", video: "city",
    title: "Food videos people stop for.",
    lead: "Film the kitchen and the plates during service. SEKT turns it into a short, warm, hungry-making video for your socials.",
    description: "AI video editor for restaurants and cafes: turn kitchen and food clips into short vertical videos for Instagram and TikTok.",
    points: [
      ["Close-ups first", "Ask for the sizzle and the plating up front and that's how it opens."],
      ["Warm, appetising colour", "One word gives every clip the same warm look."],
      ["Today's special on screen", "Ask for a caption or title and it's placed clear of the app buttons."],
    ],
    prompt: "20-second vertical, close-ups first, warm colour, upbeat music, a title with today's special",
  },
  {
    slug: "talking-videos", short: "Talking videos", video: "gym",
    title: "Talking videos without the ums.",
    lead: "Record yourself talking to camera. SEKT cuts the ums and long pauses, adds word-by-word captions and frames you for vertical.",
    description: "AI video editor for talking-head videos, coaches and podcasters: remove filler words and pauses and add captions automatically.",
    points: [
      ["Ums and pauses gone", "Filler words and dead air are cut in one sentence. Fix any cut by editing the transcript."],
      ["Captions that pop", "Word-by-word captions in five styles, readable with the sound off."],
      ["You stay in frame", "Landscape recordings are reframed to 9:16 around your face."],
    ],
    prompt: "Cut the ums and long pauses, add word-by-word captions, vertical",
  },
  {
    slug: "small-business", short: "Small business", video: "city",
    title: "Product videos for your shop.",
    lead: "Film your product on your phone. SEKT makes a short, punchy video for ads and socials, sized for every platform.",
    description: "AI video editor for small businesses: turn phone clips of your products into short ads for Instagram, TikTok and YouTube.",
    points: [
      ["Strongest shot first", "The first second decides if people watch. SEKT opens on your best one."],
      ["Every platform at once", "TikTok, Reels, Shorts, YouTube and square from one export."],
      ["No editor needed", "Describe it, then refine by chatting: shorter, warmer, swap the music, undo."],
    ],
    prompt: "15-second vertical product ad, strongest shot first, punchy colour, captions",
  },
];

export const useCaseBySlug = (slug: string) => USE_CASES.find((u) => u.slug === slug);
