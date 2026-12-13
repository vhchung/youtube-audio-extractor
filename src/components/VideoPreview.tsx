import { useEffect, useRef, useState } from "react";
import { fmtBytes } from "../lib/localMedia";
import type { PlayerControls } from "../lib/ytplayer";
import { createPlayer } from "../lib/ytplayer";
import { fmtTime } from "../lib/time";
import type { VideoMeta } from "../types";

interface Props {
  meta: VideoMeta;
  streamUrl?: string;
  onPlayerReady: (controls: PlayerControls | null) => void;
  onNewVideo?: () => void;
}

/** YouTube embed player hoặc trình phát Video/Audio cục bộ + nút đánh dấu mốc thời gian. */
export default function VideoPreview({ meta, streamUrl, onPlayerReady, onNewVideo }: Props) {
  const holderRef = useRef<HTMLDivElement>(null);
  const mediaRef = useRef<HTMLVideoElement | HTMLAudioElement | null>(null);
  const controlsRef = useRef<PlayerControls | null>(null);
  const [playing, setPlaying] = useState(false);
  const [current, setCurrent] = useState(0);
  const [embedFailed, setEmbedFailed] = useState(false);
  const [loading, setLoading] = useState(true);

  const isLocal = meta.source_type === "local";
  const isLocalAudio = isLocal && meta.media_kind === "audio";

  useEffect(() => {
    setEmbedFailed(false);
    setCurrent(0);
    setPlaying(false);

    if (isLocal) {
      setLoading(false);
      const el = mediaRef.current;
      if (!el) {
        controlsRef.current = null;
        onPlayerReady(null);
        return;
      }
      const localControls: PlayerControls = {
        play: () => {
          void el.play().catch(() => {});
        },
        pause: () => el.pause(),
        seek: (seconds: number) => {
          el.currentTime = seconds;
          setCurrent(seconds);
        },
        currentTime: () => el.currentTime || 0,
        destroy: () => {
          el.pause();
        },
      };
      controlsRef.current = localControls;
      onPlayerReady(localControls);
      return () => {
        onPlayerReady(null);
        controlsRef.current = null;
      };
    }

    let cancelled = false;
    let controls: PlayerControls | null = null;
    setLoading(true);

    const mount = holderRef.current?.querySelector("div");
    if (!mount) return;

    createPlayer(mount, meta.id, {
      onReady: () => setLoading(false),
      onStateChange: (state) => {
        // 1 = playing, 2 = paused, 0 = ended
        setPlaying(state === 1);
      },
      onError: () => setEmbedFailed(true),
    })
      .then((c) => {
        if (cancelled) {
          c.destroy();
          return;
        }
        controls = c;
        controlsRef.current = c;
        onPlayerReady(c);
      })
      .catch(() => setEmbedFailed(true));

    const timer = window.setInterval(() => {
      const c = controlsRef.current;
      if (c) setCurrent(c.currentTime());
    }, 250);

    return () => {
      cancelled = true;
      window.clearInterval(timer);
      onPlayerReady(null);
      try {
        controls?.destroy();
      } catch {
        /* player có thể đã bị thay thế */
      }
      controlsRef.current = null;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [meta.id, isLocal, streamUrl]);

  const markTime = (kind: "start" | "end") => {
    const c = controlsRef.current;
    if (!c) return;
    const t = c.currentTime();
    const ev = new CustomEvent("yt-mark", { detail: { kind, time: t } });
    window.dispatchEvent(ev);
  };

  const sizeLabel = fmtBytes(meta.size_bytes);

  return (
    <section className="preview">
      <div className="preview-media">
        {isLocal ? (
          embedFailed ? (
            <div className="local-preview-fallback">
              <p>
                Trình phát của cửa sổ không giải mã trực tiếp được codec của file này — bạn vẫn có
                thể nhập khoảng thời gian và trích xuất bình thường bằng ffmpeg.
              </p>
            </div>
          ) : isLocalAudio ? (
            <div className="audio-player-box">
              <div className="audio-badge" aria-hidden="true">
                🎵
              </div>
              <div className="audio-player-main">
                <div className="audio-file-meta">
                  <span>{meta.filename || meta.title}</span>
                  {sizeLabel && <span className="chip">{sizeLabel}</span>}
                </div>
                <audio
                  ref={(el) => {
                    mediaRef.current = el;
                  }}
                  controls
                  preload="metadata"
                  src={streamUrl}
                  onPlay={() => setPlaying(true)}
                  onPause={() => setPlaying(false)}
                  onEnded={() => setPlaying(false)}
                  onTimeUpdate={(e) => setCurrent(e.currentTarget.currentTime)}
                  onError={() => setEmbedFailed(true)}
                />
              </div>
            </div>
          ) : (
            <div className="player-box">
              <video
                ref={(el) => {
                  mediaRef.current = el;
                }}
                className="local-video-el"
                controls
                preload="metadata"
                src={streamUrl}
                onPlay={() => setPlaying(true)}
                onPause={() => setPlaying(false)}
                onEnded={() => setPlaying(false)}
                onTimeUpdate={(e) => setCurrent(e.currentTarget.currentTime)}
                onError={() => setEmbedFailed(true)}
              />
            </div>
          )
        ) : embedFailed ? (
          <div className="embed-fallback">
            <img src={meta.thumbnail} alt={meta.title} />
            <p>Video không cho phép nhúng preview — vẫn trích xuất được bình thường.</p>
          </div>
        ) : (
          <div className="player-box">
            {loading && <div className="player-loading">Đang tải player...</div>}
            <div ref={holderRef} className="player-holder">
              <div />
            </div>
          </div>
        )}
      </div>

      <div className="preview-info">
        <div className="preview-head">
          <h2 title={meta.title}>{meta.title}</h2>
          {onNewVideo && (
            <button className="btn ghost small" onClick={onNewVideo}>
              {isLocal ? "📂 Đổi nguồn khác" : "🎬 Đổi video"}
            </button>
          )}
        </div>
        <p className="sub">
          {meta.uploader && <span>{meta.uploader} · </span>}
          {isLocal && !isLocalAudio && sizeLabel && <span>{sizeLabel} · </span>}
          <span>Thời lượng: {meta.duration ? fmtTime(meta.duration) : "không rõ"}</span>
        </p>
        {!embedFailed && (
          <div className="player-toolbar">
            <button
              className="btn ghost"
              onClick={() => (playing ? controlsRef.current?.pause() : controlsRef.current?.play())}
            >
              {playing ? "❚❚ Tạm dừng" : "▶ Phát"}
            </button>
            <span className="time-now">{fmtTime(current)}</span>
            <span className="spacer" />
            <button className="btn ghost" onClick={() => markTime("start")}>
              ⟵ Đặt bắt đầu tại đây
            </button>
            <button className="btn ghost" onClick={() => markTime("end")}>
              Đặt kết thúc tại đây ⟶
            </button>
          </div>
        )}
      </div>
    </section>
  );
}
