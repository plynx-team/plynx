import { useEffect, useRef, useState } from "react";

import { browseFilesystem } from "../api/client";
import type { FilesystemListing } from "../api/types.gen";
import { FeatherIcon } from "./FeatherIcon";

function joinPath(folder: string, name: string) {
  return folder === "." ? name : folder.replace(/\/$/, "") + "/" + name;
}

export function LocalPathPicker({ kind, disabled, onSelect }: {
  kind: "file" | "directory";
  disabled: boolean;
  onSelect: (path: string) => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [folder, setFolder] = useState<string | null>(null);
  const [listing, setListing] = useState<FilesystemListing | null>(null);
  const [address, setAddress] = useState("");
  const [error, setError] = useState("");
  const navigate = (path: string) => {
    setError("");
    setListing(null);
    setAddress(path);
    setFolder(path);
  };

  useEffect(() => {
    if (folder === null) return;
    const controller = new AbortController();
    async function load(path: string) {
      try {
        const result = await browseFilesystem(kind, path, controller.signal);
        if (!controller.signal.aborted) {
          setListing(result);
          setAddress(result.path);
        }
      } catch {
        if (!controller.signal.aborted) setError("Cannot open this directory. Enter another path.");
      }
    }
    void load(folder);
    return () => controller.abort();
  }, [folder, kind]);

  const select = (path: string) => {
    onSelect(path);
    dialog.current?.close();
  };

  const canGo = address.trim() !== "" && address !== (listing?.path ?? folder);

  return <>
    <button
      type="button"
      className="control-button path-picker-action"
      disabled={disabled}
      aria-label={`Browse for local ${kind}`}
      onClick={() => { navigate("."); dialog.current?.showModal(); }}
    >
      <FeatherIcon name="folder" size={11} />
      <span>Browse…</span>
    </button>
    <dialog ref={dialog} onClose={() => setFolder(null)} aria-label={`Choose local ${kind}`}
      className="m-auto w-[32rem] max-w-[95vw] rounded border p-4 backdrop:bg-black/40"
      style={{ background: "var(--bg-app)", color: "var(--text-primary)" }}>
      <h3 className="mb-2 font-semibold">Choose local {kind}</h3>
      <div className="flex gap-2">
        <input aria-label="Directory path" className="min-w-0 flex-1" value={address}
          onChange={(e) => setAddress(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter") {
              e.preventDefault();
              if (canGo) navigate(address);
            }
          }} />
        <button type="button" className="control-button" disabled={!canGo} onClick={() => navigate(address)}>Go</button>
      </div>
      <div className="my-2 max-h-[50vh] overflow-auto">
        {error && <p role="alert">{error}</p>}
        {!listing && !error && <p>Loading…</p>}
        {listing && <>
          {listing.parent !== listing.path && <button type="button" className="control-button" onClick={() => navigate(listing.parent)}>Up one folder</button>}
          {listing.entries.map(entry => <button type="button" key={entry.name}
            className="block w-full break-all px-2 py-1 text-left hover:underline"
            onClick={() => entry.directory ? navigate(joinPath(listing.path, entry.name)) : select(joinPath(listing.value, entry.name))}>
            {entry.name}{entry.directory && "/"}
          </button>)}
          {!listing.entries.length && <p>No {kind === "directory" ? "subfolders" : "entries"}.</p>}
        </>}
      </div>
      <div className="flex justify-end gap-2">
        <button type="button" className="control-button" onClick={() => dialog.current?.close()}>Cancel</button>
        {kind === "directory" && <button type="button" className="control-button" disabled={!listing || address !== listing.path}
          onClick={() => listing && select(listing.value)}>Use this directory</button>}
      </div>
    </dialog>
  </>;
}
