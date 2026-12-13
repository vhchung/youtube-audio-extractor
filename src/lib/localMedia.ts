/** Danh sách định dạng file cục bộ được hỗ trợ và hàm tiện ích. */

export const VIDEO_EXTENSIONS = [
  "mp4",
  "mkv",
  "mov",
  "avi",
  "webm",
  "flv",
  "m4v",
  "mpeg",
  "mpg",
  "ts",
  "wmv",
  "3gp",
] as const;

export const AUDIO_EXTENSIONS = [
  "mp3",
  "wav",
  "m4a",
  "aac",
  "flac",
  "ogg",
  "opus",
  "wma",
] as const;

export const ALL_MEDIA_EXTENSIONS = [...VIDEO_EXTENSIONS, ...AUDIO_EXTENSIONS] as const;

const SUPPORTED_SET = new Set<string>(ALL_MEDIA_EXTENSIONS);

export function getExtension(pathOrName: string): string {
  const base = pathOrName.split(/[/\\]/).pop() ?? "";
  const idx = base.lastIndexOf(".");
  if (idx <= 0) return "";
  return base.slice(idx + 1).toLowerCase();
}

export function isSupportedMediaPath(pathOrName: string): boolean {
  return SUPPORTED_SET.has(getExtension(pathOrName));
}

export function fmtBytes(bytes?: number): string {
  if (!bytes || bytes <= 0) return "";
  const units = ["B", "KB", "MB", "GB"];
  let val = bytes;
  let idx = 0;
  while (val >= 1024 && idx < units.length - 1) {
    val /= 1024;
    idx += 1;
  }
  return `${val >= 10 || idx === 0 ? val.toFixed(0) : val.toFixed(1)} ${units[idx]}`;
}
