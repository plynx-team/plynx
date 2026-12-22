import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useState } from "react";
import { afterEach, beforeAll, expect, it, vi } from "vitest";
import * as client from "../api/client";
import { LiteralWidget } from "../graph/LiteralWidget";
import { PortInput } from "./PortInput";
import { StageInputForm } from "./StageInputForm";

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

it.each(["file", "directory"] as const)("edits a %s URI in the operation editor", async (kind) => {
  const folder = kind === "directory";
  const managed = "file:///workspace/.plynx/uploads/folder-123/dataset";
  const fileUpload = vi.spyOn(client, "uploadFile").mockResolvedValue({ path: ".plynx/uploads/video.mp4" });
  const directoryUpload = vi.spyOn(client, "uploadDirectory").mockResolvedValue({ uri: managed });
  const browse = vi.spyOn(client, "browseFilesystem")
    .mockResolvedValueOnce({
      path: "/workspace", parent: "/", value: ".",
      entries: [{ name: "data", directory: true }, ...(folder ? [] : [{ name: "video.mp4", directory: false }])],
    })
    .mockResolvedValueOnce({ path: "/workspace/data", parent: "/workspace", value: "data", entries: [] });

  function Editor() {
    const [value, change] = useState<unknown>("");
    return <LiteralWidget
      port={{ name: "source", type: "str", required: true, nullable: false, default: null,
        uri_kind: kind, media: folder ? null : "video/*" }}
      value={value} onChange={change} />;
  }
  render(<Editor />);
  const pathInput = screen.getByTestId("inspector-input-source");
  fireEvent.change(pathInput, { target: { value: "file:///tmp/pasted" } });
  expect(pathInput).toHaveValue("file:///tmp/pasted");
  fireEvent.click(screen.getByRole("button", { name: `Browse server for ${kind}` }));
  if (folder) {
    fireEvent.click(await screen.findByRole("button", { name: "data/" }));
    await screen.findByDisplayValue("/workspace/data");
    fireEvent.click(screen.getByRole("button", { name: "Use this directory" }));
    expect(pathInput).toHaveValue("data");
  } else {
    fireEvent.click(await screen.findByRole("button", { name: "video.mp4" }));
    expect(browse).toHaveBeenCalledWith("file", ".", expect.any(AbortSignal), "video/*");
    expect(pathInput).toHaveValue("video.mp4");
  }
  expect(fileUpload).not.toHaveBeenCalled();
  expect(directoryUpload).not.toHaveBeenCalled();

  const chooser = screen.getByLabelText(`Upload ${folder ? "folder" : "file"} from device for source`);
  const file = new File(["video data"], "video.mp4", { type: "video/mp4" });
  if (folder) {
    expect(chooser).toHaveAttribute("webkitdirectory");
    Object.defineProperty(file, "webkitRelativePath", { value: "dataset/nested/video.mp4" });
  } else {
    expect(chooser).toHaveAttribute("accept", "video/*");
  }
  fireEvent.change(chooser, { target: { files: [file] } });
  await waitFor(() => expect(pathInput).toHaveValue(folder ? managed : ".plynx/uploads/video.mp4"));
  if (folder) expect(directoryUpload).toHaveBeenCalledWith([file], expect.any(AbortSignal));
  else expect(fileUpload).toHaveBeenCalledWith(file, expect.any(AbortSignal));
  fireEvent.change(pathInput, { target: { value: "" } });
  expect(pathInput).toHaveValue("");
});

it("submits one folder URI from a stage and preserves the previous value on failure or cancellation", async () => {
  const onSubmit = vi.fn().mockResolvedValue(undefined);
  const uri = "file:///workspace/.plynx/uploads/folder-123/dataset";
  const upload = vi.spyOn(client, "uploadDirectory")
    .mockRejectedValueOnce(new Error("Folder contents exceed the size limit"))
    .mockImplementationOnce((_files, signal) => new Promise((_resolve, reject) => {
      signal.addEventListener("abort", () => reject(signal.reason), { once: true });
    }))
    .mockResolvedValueOnce({ uri });
  render(<StageInputForm
    fields={[{ ref: "$reader.source", name: "source", label: "Dataset", node_id: "reader",
      type: "str", uri_kind: "directory", required: true, nullable: false,
      default: null, source: "declared", has_preset: false, preset: null }]}
    onSubmit={onSubmit} action="Start Run" />);
  const pathInput = screen.getByLabelText(/Dataset/);
  fireEvent.change(pathInput, { target: { value: "existing/folder" } });
  const file = new File(["data"], "measurements.csv");
  Object.defineProperty(file, "webkitRelativePath", { value: "dataset/nested/measurements.csv" });
  const chooseFolder = (files: File[]) => fireEvent.change(
    screen.getByLabelText("Upload folder from device for source"), { target: { files } },
  );
  chooseFolder([]);
  expect(screen.getByRole("alert")).toHaveTextContent("Select a folder containing at least one file");
  expect(upload).not.toHaveBeenCalled();
  chooseFolder([file]);
  expect(await screen.findByRole("alert")).toHaveTextContent("Folder contents exceed the size limit");
  expect(pathInput).toHaveValue("existing/folder");
  chooseFolder([file]);
  expect(screen.getByRole("button", { name: "Start Run" })).toBeDisabled();
  fireEvent.click(screen.getByRole("button", { name: "Cancel upload" }));
  await waitFor(() => expect(screen.getByRole("button", { name: "Start Run" })).toBeEnabled());
  expect(pathInput).toHaveValue("existing/folder");
  chooseFolder([file]);
  await waitFor(() => expect(pathInput).toHaveValue(uri));
  fireEvent.click(screen.getByRole("button", { name: "Start Run" }));
  expect(onSubmit).toHaveBeenCalledWith({ "reader.source": uri });
});
