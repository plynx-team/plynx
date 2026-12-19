import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeAll, expect, it, vi } from "vitest";
import * as client from "../api/client";
import { PortInput } from "./PortInput";

beforeAll(() => {
  HTMLDialogElement.prototype.showModal ??= function () { this.setAttribute("open", ""); };
  HTMLDialogElement.prototype.close ??= function () { this.removeAttribute("open"); };
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

it.each(["file", "directory"] as const)("selects a local %s without uploading", async (kind) => {
  const onChange = vi.fn();
  const upload = vi.spyOn(client, "uploadFile");
  const browse = vi.spyOn(client, "browseFilesystem")
    .mockResolvedValueOnce({
      path: "/workspace", parent: "/", value: ".",
      entries: [{ name: "my inputs", directory: true }],
    })
    .mockResolvedValueOnce({
      path: "/workspace/my inputs", parent: "/workspace", value: "my inputs",
      entries: kind === "file" ? [{ name: "a.txt", directory: false }] : [],
    });
  render(<PortInput port={{ name: "input", type: kind }} value="" onChange={onChange} fileDropZone />);
  fireEvent.click(screen.getByRole("button", { name: `Browse for local ${kind}` }));
  fireEvent.click(await screen.findByRole("button", { name: "my inputs/" }));
  await screen.findByDisplayValue("/workspace/my inputs");
  const path = kind === "file" ? "my inputs/a.txt" : "my inputs";
  fireEvent.click(await screen.findByRole("button", { name: kind === "file" ? "a.txt" : "Use this directory" }));
  expect(browse).toHaveBeenLastCalledWith(kind, "/workspace/my inputs", expect.any(AbortSignal));
  expect(onChange).toHaveBeenCalledWith(path, path);
  expect(upload).not.toHaveBeenCalled();
});
