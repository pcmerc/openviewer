import { Download, File, FileImage, FileText, Paperclip, Trash2, Upload } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { api, type StudyDocument, type StudyDocuments } from "../api";
import { relTime } from "../time";
import { useToast } from "./ui";

const ACCEPT = ".pdf,.docx,.png,.jpg,.jpeg,.txt,application/pdf,image/png,image/jpeg,text/plain";

function size(n: number) {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${Math.round(n / 1024)} KB`;
  return `${(n / (1024 * 1024)).toFixed(1)} MB`;
}

function kind(d: StudyDocument) {
  if (d.content_type === "application/pdf") return { label: "PDF", Icon: FileText };
  if (d.content_type.startsWith("image/")) return { label: d.content_type === "image/png" ? "PNG" : "JPEG", Icon: FileImage };
  if (d.content_type.includes("wordprocessingml")) return { label: "Word", Icon: FileText };
  return { label: "Text", Icon: File };
}

/** Files attached to a study, such as reports from other systems: list, download, upload, delete. */
export default function Documents({ studyId }: { studyId: string }) {
  const toast = useToast();
  const [data, setData] = useState<StudyDocuments | null>(null);
  const [busy, setBusy] = useState<string | null>(null); // name of the file being uploaded
  const [over, setOver] = useState(false);
  const input = useRef<HTMLInputElement>(null);

  const load = useCallback(() => api.documents(studyId).then(setData, () => setData(null)), [studyId]);
  useEffect(() => {
    load();
  }, [load]);

  const send = async (files: FileList | File[]) => {
    if (!data?.can_upload) return;
    for (const f of Array.from(files)) {
      if (f.size > data.max_mb * 1024 * 1024) {
        toast(`${f.name} is larger than ${data.max_mb} MB.`, "warn");
        continue;
      }
      setBusy(f.name);
      try {
        await api.uploadDocument(studyId, f);
        toast(`Attached ${f.name}`);
      } catch (e) {
        toast(`${f.name}: ${(e as Error).message}`, "warn");
      }
    }
    setBusy(null);
    load();
  };

  const remove = async (d: StudyDocument) => {
    if (!confirm(`Delete ${d.filename}? It is removed for everyone.`)) return;
    try {
      await api.deleteDocument(studyId, d.id);
      load();
    } catch (e) {
      toast((e as Error).message, "warn");
    }
  };

  if (!data) return null;
  return (
    <section
      className={`docs${over ? " over" : ""}`}
      aria-label="Attached documents"
      onDragOver={data.can_upload ? (e) => { e.preventDefault(); setOver(true); } : undefined}
      onDragLeave={() => setOver(false)}
      onDrop={data.can_upload ? (e) => { e.preventDefault(); setOver(false); if (e.dataTransfer.files.length) send(e.dataTransfer.files); } : undefined}
    >
      <div className="rp-label">
        <span><Paperclip size={13} /> Attached documents{data.items.length > 0 && ` (${data.items.length})`}</span>
        {data.can_upload && (
          <button className="btn sm" disabled={!!busy} onClick={() => input.current?.click()} title={`${data.accepted}, up to ${data.max_mb} MB`}>
            <Upload size={14} /> {busy ? "Uploading…" : "Upload"}
          </button>
        )}
      </div>
      <input
        ref={input}
        type="file"
        multiple
        accept={ACCEPT}
        hidden
        onChange={(e) => {
          if (e.target.files?.length) send(e.target.files);
          e.target.value = "";
        }}
      />
      {data.items.length === 0 && !busy ? (
        <div className="docs-empty faint">
          {data.can_upload
            ? `No documents yet. Upload a report from another system, or drop a file here (${data.accepted}, up to ${data.max_mb} MB).`
            : "No documents attached."}
        </div>
      ) : (
        <ul className="docs-list">
          {busy && (
            <li className="docs-item faint">
              <Upload size={16} />
              <span className="docs-name">{busy}</span>
              <span>Uploading…</span>
            </li>
          )}
          {data.items.map((d) => {
            const { label, Icon } = kind(d);
            return (
              <li key={d.id} className="docs-item">
                <Icon size={16} className="faint" />
                <div className="docs-main">
                  <a className="docs-name" href={api.documentUrl(studyId, d.id)} download={d.filename} title={`Download ${d.filename}`}>
                    {d.filename}
                  </a>
                  <div className="docs-meta faint">
                    {label} · {size(d.size)} · {d.uploaded_by}{d.uploaded_at && ` · ${relTime(d.uploaded_at)}`}
                  </div>
                </div>
                <a className="btn ghost icon sm" href={api.documentUrl(studyId, d.id)} download={d.filename} aria-label={`Download ${d.filename}`}>
                  <Download size={14} />
                </a>
                {d.can_delete && (
                  <button className="btn ghost icon sm" aria-label={`Delete ${d.filename}`} title="Delete" onClick={() => remove(d)}>
                    <Trash2 size={14} />
                  </button>
                )}
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}
