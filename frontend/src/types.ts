export interface StockVoice {
  id: string;
  name: string;
  style?: string;
  gender?: string;
  languages?: string[];
  sample_url?: string | null;
  author?: string | null;
  uses?: number;
}

export interface DefaultVoice {
  slot_index: number;
  voice_mode: 'clone' | 'stock';
  voice_id: string;
  voice_name: string;
  sample_url?: string | null;
}

export interface SavedVoice {
  id: string;
  name: string;
  voice_mode: 'clone' | 'stock';
  voice_id?: string | null;
  sample_url?: string | null;
  ref_audio_path?: string | null;
}

export interface Project {
  id: string;
  title: string;
  source_type: string;
  source_url: string | null;
  source_lang: string;
  target_lang: string;
  status: string;
  stage: string;
  progress: number;
  error: string | null;
  error_code: string | null;
  language_warning: string | null;
  duration: number;
  start_from_seconds?: number;
  is_video: number;
  proxy_used: number;
  is_demo: number;
  created_at: number;
  updated_at: number;
  has_media: boolean;
  has_original_audio: boolean;
  has_voiceover: boolean;
  has_export: boolean;
  can_undo_merge: boolean;
  pending_tts_count: number;
  mix_outdated: boolean;
  media_url: string | null;
  original_audio_url: string | null;
  voiceover_url: string | null;
  export_url: string | null;
}

export interface Speaker {
  id: string;
  project_id: string;
  speaker_index: number;
  label: string;
  color: string;
  voice_mode: 'clone' | 'stock';
  stock_voice_id: string | null;
  stock_voice_name: string | null;
  ref_audio_path: string | null;
  ref_audio_url: string | null;
  ref_text: string | null;
  ref_start: number | null;
  ref_end: number | null;
  ref_duration: number;
  utterance_count: number;
  speaking_seconds: number;
}

export interface Utterance {
  id: string;
  project_id: string;
  seq: number;
  speaker_id: string;
  start_time: number;
  end_time: number;
  source_text: string;
  translated_text: string;
  tts_status: string;
  tts_duration: number;
  speed_ratio: number;
}

export interface ProjectDetail {
  project: Project;
  speakers: Speaker[];
  utterances: Utterance[];
}
