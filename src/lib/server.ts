/** HTTP client cho Python sidecar. */

import type { AudioFormat, ExtractOptions, JobState, VideoMeta } from "../types";

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}

async function parseError(resp: Response): Promise<never> {
  let detail = `Lỗi server (${resp.status})`;
  try {
    const body = await resp.json();
    if (body?.detail) detail = String(body.detail);
  } catch {
    /* giữ thông báo mặc định */
  }
  throw new ApiError(resp.status, detail);
}

export class ServerClient {
  constructor(public base: string) {}

  async health(): Promise<boolean> {
    try {
      const resp = await fetch(`${this.base}/api/health`, { signal: AbortSignal.timeout(4000) });
      return resp.ok;
    } catch {
      return false;
    }
  }

  async metadata(url: string, signal?: AbortSignal): Promise<VideoMeta> {
    const resp = await fetch(`${this.base}/api/metadata?url=${encodeURIComponent(url)}`, {
      signal,
    });
    if (!resp.ok) await parseError(resp);
    return resp.json();
  }

  async probeLocal(path: string, signal?: AbortSignal): Promise<VideoMeta> {
    const resp = await fetch(`${this.base}/api/local/probe`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ path }),
      signal,
    });
    if (!resp.ok) await parseError(resp);
    return resp.json();
  }

  async uploadLocal(file: File, signal?: AbortSignal): Promise<VideoMeta> {
    const resp = await fetch(
      `${this.base}/api/local/upload?filename=${encodeURIComponent(file.name)}`,
      {
        method: "POST",
        headers: { "Content-Type": "application/octet-stream" },
        body: file,
        signal,
      },
    );
    if (!resp.ok) await parseError(resp);
    return resp.json();
  }

  resolveStreamUrl(streamPath?: string): string {
    if (!streamPath) return "";
    if (/^https?:\/\//i.test(streamPath)) return streamPath;
    return `${this.base}${streamPath}`;
  }

  async extract(opts: ExtractOptions): Promise<string> {
    const resp = await fetch(`${this.base}/api/extract`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        url: opts.url,
        local_id: opts.localId,
        start: opts.start,
        end: opts.end,
        format: opts.format,
        quality: opts.quality,
        voice_only: opts.voiceOnly,
        title: opts.title,
      }),
    });
    if (!resp.ok) await parseError(resp);
    const data = await resp.json();
    return data.job_id as string;
  }

  async job(id: string): Promise<JobState> {
    const resp = await fetch(`${this.base}/api/jobs/${id}`);
    if (!resp.ok) await parseError(resp);
    return resp.json();
  }

  async cancel(id: string): Promise<JobState> {
    const resp = await fetch(`${this.base}/api/jobs/${id}/cancel`, { method: "POST" });
    if (!resp.ok) await parseError(resp);
    return resp.json();
  }

  fileUrl(id: string): string {
    return `${this.base}/api/jobs/${id}/file`;
  }
}

export function defaultQuality(format: AudioFormat): string {
  return format === "wav" ? "44100" : "192";
}
