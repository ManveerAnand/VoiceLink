export const CUDA_TORCH = "torch==2.14.1+cu126"; // The exact CUDA build makes pip replace an existing CPU build.
export const CUDA_TORCH_INDEX = "https://download.pytorch.org/whl/cu126";

export function qwen3TorchPackage(cudaTorchWorks: boolean): string | null {
  return cudaTorchWorks ? null : CUDA_TORCH;
}

export function setupTorchPackage(options: { useGpu: boolean; gpuAvailable: boolean; cudaTorchWorks: boolean }): string | null {
  return options.useGpu && options.gpuAvailable ? qwen3TorchPackage(options.cudaTorchWorks) : null;
}

/** pip cannot replace files an administrator created in the data folder (e.g. a manual install from an admin window) */
export function accessDeniedHint(e: unknown): string | null {
  return /\[WinError 5\]|Access is denied/i.test(String(e))
    ? "Windows blocked changes to files in the VoiceLink data folder, most likely because they were created from an administrator window. Choose a new data folder in Setup, or run VoiceLink once as administrator and retry."
    : null;
}

// What faster-qwen3-tts needs at runtime. Bump QWEN3_RUNTIME_VERSION in lib.rs when this changes.
// faster-qwen3-tts and qwen-tts-hf go in with --no-deps: their own dependency lists pull in
// gradio (a demo UI with ~60 packages) and let pip swap the PyTorch build. These are the imports
// they really need.
export const QWEN3_RUNTIME_DEPS = [
  // 5.15.1 is what faster-qwen3-tts was verified with; newer 5.x (e.g. 5.23) crashes
  // qwen-tts's speech encoder ("property 'upsample' has no setter")
  "transformers==5.15.1",
  "huggingface-hub>=1.5.0,<2.0",
  "accelerate==1.12.0",
  "librosa==0.11.0",
  "torchaudio==2.11.1",
  "onnxruntime==1.32.0",
  "sox==1.5.0",
  "einops==0.8.2",
];
export const QWEN3_RUNTIME_PACKAGES = ["faster-qwen3-tts==0.5.4", "qwen-tts-hf==0.1.1.post1"];
export const QWEN3_IMPORT_CHECK = "import faster_qwen3_tts, qwen_tts, torchaudio, librosa, onnxruntime, sox, einops, accelerate, torch, sys; "
  + "sys.exit(0 if torch.cuda.is_available() else 'NO_CUDA')";

// Failures worth waiting out. Anything else (bad package, disk full) fails right away.
const NETWORK_ERROR = /connect|timed out|timeout|resolve|getaddrinfo|network|retries exceeded|ssl|reset|aborted|remote end|unreachable|offline/i;

export function isNetworkError(e: unknown): boolean {
  return NETWORK_ERROR.test(String(e).split("stderr:").pop()!);
}

export function retryDelaySeconds(attempt: number): number {
  return Math.min(60, 5 * 2 ** (attempt - 1));
}

/** Extract the most useful error line from a download failure message */
export function extractDownloadError(error: string): string {
  // Look for our structured error messages first
  const errorLine = error.split("\n").find(l => l.includes("ERROR:") || l.includes("FATAL:"));
  if (errorLine) {
    return errorLine.replace(/^.*?(ERROR:|FATAL:)\s*/, "").trim();
  }
  // Fallback: truncate long errors
  const clean = error.replace(/^.*?Command failed:\s*/s, "").trim();
  return clean.length > 200 ? clean.slice(0, 200) + "..." : clean;
}

/** Message for an error dialog: never empty, so a failure can't show a blank pop-up */
export function errorText(e: unknown): string {
  const text = (e instanceof Error ? e.message : String(e ?? "")).trim();
  return text || "No details were reported. The log files are in the VoiceLink data folder.";
}
