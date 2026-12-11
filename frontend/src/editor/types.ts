export type Asset = {
  id: string; filename: string; kind: string; status: string; error: string; duration: number; width: number;
  height: number; fps: number; has_audio: boolean; flags: string[]; size_bytes: number; position: number;
  thumb: string | null; proxy: string | null; original_expires?: string | null; description?: string;
};
export type Version = {
  number: number; parent: number; prompt: string; summary: string[]; duration: number; segments: number;
  aspect: string; preview: string | null; poster?: string | null; created_at: string;
  name: string; starred: boolean; source?: string;
};
export type Seg = {
  id: string; asset_id: string; clip: string; start: number; end: number; speed: number; muted: boolean; volume?: number; note: string;
  hold?: number; // freeze-frame seconds at the end
  out_start: number; duration: number; thumb: string;
};
export type Msg = { id: string; role: string; text: string; data: any; created_at: string };
export type Job = {
  id: string; kind: string; status: string; progress: number; message: string; error: string; payload: any; result: any;
};
export type ProjectState = {
  project: { id: string; name: string; clips: number; analyzing: number; style?: string | null; sample?: boolean; aspect?: string | null };
  assets: Asset[]; versions: Version[]; current_version: number; plan: any; timeline: Seg[]; total_duration: number;
  messages: Msg[]; jobs: Job[]; exports: any[]; presets: { id: string; label: string; aspect: string; short: number }[];
  music: { id: string; title: string; moods: string[]; bpm: number; url: string; genre?: string | null; energy?: "calm" | "medium" | "energetic" | null; duration?: number | null }[];
  reference?: boolean; // a style reference has been measured for this project
  reference_style?: StyleView | null;
  limits: { max_upload_mb: number; max_asset_minutes: number; raw_minutes_per_day: number; original_retention_days: number; versions_kept?: number | null };
};

export type StyleFeature = { id: string; label: string; detail: string; kind: "edit" | "graphic"; speech?: boolean; swatch?: string };
export type StyleView = { summary: string; features: StyleFeature[]; picked: string[] | null; studied_at: string | null };
