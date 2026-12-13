import { useEffect, useRef, useState } from "react";
import { ALL_MEDIA_EXTENSIONS, isSupportedMediaPath } from "../lib/localMedia";
import { isTauri, listenNativeFileDrop, pickLocalMediaFile } from "../lib/tauri";

interface Props {
  disabled?: boolean;
  onSelectLocalPath: (path: string) => void;
  onSelectBrowserFile: (file: File) => void;
}

const ACCEPT_ATTR = ALL_MEDIA_EXTENSIONS.map((ext) => `.${ext}`).join(",");

/** Khu vực chọn hoặc kéo-thả file Video / Audio từ máy tính. */
export default function LocalFilePicker({
  disabled,
  onSelectLocalPath,
  onSelectBrowserFile,
}: Props) {
  const [dragging, setDragging] = useState(false);
  const [error, setError] = useState("");
  const fileInputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (!isTauri) return;
    let unlisten: (() => void) | undefined;
    let disposed = false;

    listenNativeFileDrop({
      onHover: (hover) => {
        if (!disabled) setDragging(hover);
      },
      onDrop: (paths) => {
        if (disabled || paths.length === 0) return;
        const target = paths[0];
        if (!isSupportedMediaPath(target)) {
          setError("Định dạng file không hỗ trợ. Hãy chọn file video hoặc audio (MP4, MKV, MOV, MP3, WAV...).");
          return;
        }
        setError("");
        onSelectLocalPath(target);
      },
    }).then((fn) => {
      if (disposed) {
        fn();
      } else {
        unlisten = fn;
      }
    });

    return () => {
      disposed = true;
      unlisten?.();
    };
  }, [disabled, onSelectLocalPath]);

  const handleBrowseClick = async () => {
    if (disabled) return;
    setError("");
    if (isTauri) {
      try {
        const picked = await pickLocalMediaFile();
        if (picked) {
          onSelectLocalPath(picked);
        }
      } catch (err) {
        setError(err instanceof Error ? err.message : String(err));
      }
      return;
    }
    fileInputRef.current?.click();
  };

  const handleBrowserFile = (file?: File) => {
    if (!file || disabled) return;
    if (!isSupportedMediaPath(file.name)) {
      setError("Định dạng file không hỗ trợ. Hãy chọn file video hoặc audio (MP4, MKV, MOV, MP3, WAV...).");
      return;
    }
    setError("");
    onSelectBrowserFile(file);
  };

  return (
    <div className="local-picker-wrap">
      <div
        className={`local-dropzone ${dragging ? "dragging" : ""} ${disabled ? "disabled" : ""}`}
        role="button"
        tabIndex={disabled ? -1 : 0}
        onClick={handleBrowseClick}
        onKeyDown={(e) => {
          if (e.key === "Enter" || e.key === " ") {
            e.preventDefault();
            handleBrowseClick();
          }
        }}
        onDragOver={(e) => {
          if (isTauri || disabled) return;
          e.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => {
          if (isTauri) return;
          setDragging(false);
        }}
        onDrop={(e) => {
          if (isTauri || disabled) return;
          e.preventDefault();
          setDragging(false);
          handleBrowserFile(e.dataTransfer.files?.[0]);
        }}
      >
        <div className="dropzone-icon" aria-hidden="true">
          📁
        </div>
        <div className="dropzone-body">
          <strong>Chọn hoặc kéo-thả Video / Audio từ máy tính</strong>
          <span>Video (MP4, MKV, MOV, AVI, WebM...) · Audio (MP3, WAV, M4A, FLAC, OGG...)</span>
        </div>
        <button
          type="button"
          className="btn ghost"
          disabled={disabled}
          onClick={(e) => {
            e.stopPropagation();
            handleBrowseClick();
          }}
        >
          Chọn file...
        </button>
      </div>

      {!isTauri && (
        <input
          ref={fileInputRef}
          type="file"
          accept={ACCEPT_ATTR}
          hidden
          onChange={(e) => {
            handleBrowserFile(e.target.files?.[0]);
            e.target.value = "";
          }}
        />
      )}

      {error && <p className="field-error">{error}</p>}
    </div>
  );
}
