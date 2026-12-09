"use client";

import { useEffect, useRef, useState } from "react";
import { ChevronLeft, ChevronRight } from "lucide-react";

export type PreviewFile = {
  id: string;
  name: string;
  mime: string;
  size: number;
  file?: File;
  kind?: string;
};

export function AttachmentPreview({
  files,
  selected,
  onSelect,
}: {
  files: PreviewFile[];
  selected: string;
  onSelect: (id: string) => void;
}) {
  const index = Math.max(
    0,
    files.findIndex((file) => file.id === selected),
  );
  const current = files[index];
  const [localUrl, setLocalUrl] = useState("");
  const [failed, setFailed] = useState(false);
  const touch = useRef<{ x: number; y: number } | null>(null);
  useEffect(() => {
    setFailed(false);
    if (!current?.file) {
      setLocalUrl("");
      return;
    }
    const url = URL.createObjectURL(current.file);
    setLocalUrl(url);
    return () => URL.revokeObjectURL(url);
  }, [current?.id, current?.file]);
  if (!current) return null;
  const move = (step: number) =>
    onSelect(files[(index + step + files.length) % files.length].id);
  const image = ["image/jpeg", "image/png", "image/webp"].includes(
    current.mime,
  );
  return (
    <div className="attachment-viewer" aria-label="Attachment preview">
      <button
        type="button"
        className="icon-button"
        aria-label="Previous attachment"
        disabled={files.length < 2}
        onClick={() => move(-1)}
      >
        <ChevronLeft size={22} />
      </button>
      <div
        className="attachment-preview"
        style={{ touchAction: "pan-y" }}
        onTouchStart={(event) => {
          touch.current = {
            x: event.touches[0].clientX,
            y: event.touches[0].clientY,
          };
        }}
        onTouchCancel={() => {
          touch.current = null;
        }}
        onTouchEnd={(event) => {
          if (!touch.current) return;
          const dx = event.changedTouches[0].clientX - touch.current.x;
          const dy = event.changedTouches[0].clientY - touch.current.y;
          if (Math.abs(dx) > 50 && Math.abs(dx) > Math.abs(dy))
            move(dx < 0 ? 1 : -1);
          touch.current = null;
        }}
      >
        {image && !failed ? (
          <img
            key={current.id}
            src={
              current.file
                ? localUrl || undefined
                : `/api/v1/attachments/${current.id}?preview=true`
            }
            alt={current.name}
            onError={() => setFailed(true)}
          />
        ) : (
          <div className="attachment-metadata">
            <strong>{current.name}</strong>
            <p>
              {current.mime || "Unknown file type"} ·{" "}
              {current.size.toLocaleString()} bytes
            </p>
            {current.kind && <p>{current.kind}</p>}
            <p>
              {failed
                ? "Image preview unavailable. Use the download button to open this file."
                : "Preview unavailable for this file type."}
            </p>
          </div>
        )}
        <p className="small" aria-live="polite">
          {index + 1} / {files.length} · {current.name}
        </p>
      </div>
      <button
        type="button"
        className="icon-button"
        aria-label="Next attachment"
        disabled={files.length < 2}
        onClick={() => move(1)}
      >
        <ChevronRight size={22} />
      </button>
    </div>
  );
}
