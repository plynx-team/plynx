import { useEffect, useRef, useState } from "react";

import { browseFilesystem } from "../api/client";
import type { FilesystemListing } from "../api/types.gen";
import { FeatherIcon } from "./FeatherIcon";

function joinPath(folder: string, name: string) {
  return folder === "." ? name : folder.replace(/\/$/, "") + "/" + name;
}

export function LocalPathPicker({ kind, disabled, server, media, onSelect }: {
  kind: "file" | "directory";
  disabled: boolean;
  server?: boolean;
  media?: string;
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
        const result = media
          ? await browseFilesystem(kind, path, controller.signal, media)
          : await browseFilesystem(kind, path, controller.signal);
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
  }, [folder, kind, media]);

  const select = (path: string) => {
    onSelect(path);
    dialog.current?.close();
  };

  const canGo = address.trim() !== "" && address !== (listing?.path ?? folder);

  return (
    <>
      <button
        type="button"
        className="control-button path-picker-action"
        disabled={disabled}
        aria-label={server ? `Browse server for ${kind}` : `Browse for local ${kind}`}
        onClick={() => {
          navigate(".");
          dialog.current?.showModal();
        }}
      >
        <FeatherIcon name="folder" size={11} />
        <span>{server ? "Browse server" : "Browse…"}</span>
      </button>
      <dialog
        ref={dialog}
        onClose={() => setFolder(null)}
        aria-label={server ? `Choose ${kind} on server` : `Choose local ${kind}`}
        className="local-path-dialog"
      >
        <header className="local-path-dialog-header">
          <h3>{server ? `Choose ${kind} on server` : `Choose local ${kind}`}</h3>
        </header>
        <div className="local-path-toolbar">
          <button
            type="button"
            className="control-button"
            title="Up one folder"
            aria-label="Up one folder"
            disabled={!listing || listing.parent === listing.path}
            onClick={() => listing && navigate(listing.parent)}
          >
            <FeatherIcon name="arrow-up" size={14} />
          </button>
          <input
            aria-label="Directory path"
            value={address}
            onChange={(e) => setAddress(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") {
                e.preventDefault();
                if (canGo) navigate(address);
              }
            }}
          />
          <button type="button" className="control-button" disabled={!canGo} onClick={() => navigate(address)}>
            Go
          </button>
        </div>
        <div className="local-path-list" aria-busy={!listing && !error}>
          {error && <p role="alert">{error}</p>}
          {!listing && !error && <p role="status">Loading…</p>}
          {listing && (
            listing.entries.length ? (
              <ul aria-label={kind === "file" ? "Files and folders" : "Folders"}>
                {listing.entries.map((entry) => (
                  <li key={entry.name}>
                    <button
                      type="button"
                      className="local-path-entry"
                      onClick={() => entry.directory
                        ? navigate(joinPath(listing.path, entry.name))
                        : select(joinPath(listing.value, entry.name))}
                    >
                      <FeatherIcon name={entry.directory ? "folder" : "file"} size={14} />
                      <span>{entry.name}{entry.directory && "/"}</span>
                      {entry.directory && <FeatherIcon name="chevron-right" size={14} />}
                    </button>
                  </li>
                ))}
              </ul>
            ) : <p role="status">No {kind === "directory" ? "subfolders" : "entries"}.</p>
          )}
        </div>
        <footer className="local-path-dialog-footer">
          <button type="button" className="control-button" onClick={() => dialog.current?.close()}>
            Cancel
          </button>
          {kind === "directory" && (
            <button
              type="button"
              className="control-button primary"
              disabled={!listing || address !== listing.path}
              onClick={() => listing && select(listing.value)}
            >
              Use this directory
            </button>
          )}
        </footer>
      </dialog>
    </>
  );
}
