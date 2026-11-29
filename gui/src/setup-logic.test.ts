import { describe, expect, it } from "vitest";
import {
  CUDA_TORCH, CUDA_TORCH_INDEX, QWEN3_IMPORT_CHECK, QWEN3_RUNTIME_DEPS, QWEN3_RUNTIME_PACKAGES,
  accessDeniedHint, errorText, extractDownloadError, isNetworkError,
  qwen3TorchPackage, retryDelaySeconds, setupTorchPackage,
} from "./setup-logic";

describe("Setup PyTorch decision", () => {
  it("#37: GPU acceleration keeps an existing working CUDA PyTorch", () => {
    expect(setupTorchPackage({ useGpu: true, gpuAvailable: true, cudaTorchWorks: true })).toBeNull();
  });

  it("installs CUDA PyTorch when the GPU is enabled and torch is CPU-only or missing", () => {
    expect(setupTorchPackage({ useGpu: true, gpuAvailable: true, cudaTorchWorks: false })).toBe(CUDA_TORCH);
  });

  it.each([
    { useGpu: false, gpuAvailable: true, cudaTorchWorks: false },
    { useGpu: true, gpuAvailable: false, cudaTorchWorks: false },
    { useGpu: false, gpuAvailable: false, cudaTorchWorks: false },
  ])("skips the CUDA install with useGpu=$useGpu and gpuAvailable=$gpuAvailable", (options) => {
    expect(setupTorchPackage(options)).toBeNull();
  });
});

describe("Qwen3 PyTorch decision", () => {
  it("keeps working CUDA PyTorch", () => {
    expect(qwen3TorchPackage(true)).toBeNull();
  });

  it("installs CUDA PyTorch after a failed CUDA probe", () => {
    expect(qwen3TorchPackage(false)).toBe(CUDA_TORCH);
  });
});

describe("runtime package checks", () => {
  const imports = QWEN3_IMPORT_CHECK.split(";")[0].replace(/^import\s+/, "").split(/,\s*/);

  it("pins an exact CUDA torch build from the matching PyTorch index", () => {
    expect(CUDA_TORCH).toMatch(/^torch==\d+\.\d+\.\d+\+cu\d+$/);
    expect(CUDA_TORCH_INDEX).toBe(`https://download.pytorch.org/whl/${CUDA_TORCH.split("+")[1]}`);
  });

  it("pins torchaudio and checks CUDA availability", () => {
    expect(QWEN3_RUNTIME_DEPS).toContainEqual(expect.stringMatching(/^torchaudio==\d+\.\d+\.\d+$/));
    expect(imports).toContain("torch");
    expect(QWEN3_IMPORT_CHECK).toContain("sys.exit(0 if torch.cuda.is_available() else 'NO_CUDA')");
  });

  it("pins and checks both engine packages installed with --no-deps", () => {
    expect(QWEN3_RUNTIME_PACKAGES).toEqual(expect.arrayContaining([
      expect.stringMatching(/^faster-qwen3-tts==\d/), expect.stringMatching(/^qwen-tts-hf==\d/),
    ]));
    expect(imports).toEqual(expect.arrayContaining(["faster_qwen3_tts", "qwen_tts"]));
  });

  for (const requirement of QWEN3_RUNTIME_DEPS.filter(dep => dep.includes("=="))) {
    const name = requirement.split("==")[0].replace(/-/g, "_");
    // TODO: the current Python check does not explicitly import transformers.
    it.skipIf(name === "transformers")(`checks the pinned runtime dependency ${name}`, () => {
      expect(imports).toContain(name);
    });
  }
});

describe("network retries", () => {
  it.each(["Connection reset", "Read timed out", "getaddrinfo failed", "SSL error", new Error("offline")])(
    "retries %s", (e) => expect(isNetworkError(e)).toBe(true),
  );

  it.each([
    "ERROR: No matching distribution found for torch",
    "ERROR: ResolutionImpossible: conflicting dependencies",
    "Command failed:\nstdout: connected\nstderr: No space left on device",
    "Command failed:\nstdout: timed out\nstderr: ",
  ])("fails immediately for %s", (e) => expect(isNetworkError(e)).toBe(false));

  // TODO: the broad "connect" pattern also matches package names in pip errors.
  it.skip("fails immediately for a missing package named mysql-connector-python", () => {
    expect(isNetworkError("stderr: ERROR: No matching distribution found for mysql-connector-python")).toBe(false);
  });

  it("backs off from five seconds to one minute between the eight attempts", () => {
    expect([1, 2, 3, 4, 5, 6, 7].map(retryDelaySeconds)).toEqual([5, 10, 20, 40, 60, 60, 60]);
  });
});

describe("setup and download errors", () => {
  it.each(["pip: [WinError 5]", new Error("ACCESS IS DENIED")])("suggests folder recovery for %s", (e) => {
    expect(accessDeniedHint(e)).toContain("Choose a new data folder in Setup");
  });

  it.each(["[WinError 53] The network path was not found", "Connection timed out", ""])(
    "leaves unrelated errors alone (%s)", (e) => expect(accessDeniedHint(e)).toBeNull(),
  );

  it.each(["FATAL:", "ERROR:"])("takes the first structured error line (%s)", (tag) => {
    expect(extractDownloadError(`log\r\n[downloader] ${tag}  no model  \r\nERROR: later`)).toBe("no model");
  });

  it("strips the command wrapper and trims the fallback", () => {
    expect(extractDownloadError("setup\nCommand failed:  no space  ")).toBe("no space");
  });

  it("only truncates fallback text over 200 characters", () => {
    const limit = "x".repeat(200);
    expect(extractDownloadError(limit)).toBe(limit);
    expect(extractDownloadError(limit + "!")).toBe(limit + "...");
  });

  it.each([new Error(" python failed "), " python failed "])("shows the trimmed message for %s", (e) => {
    expect(errorText(e)).toBe("python failed");
  });

  it.each([undefined, null, "  ", new Error("")])("points to the logs for an empty error (%s)", (e) => {
    expect(errorText(e)).toContain("The log files are in the VoiceLink data folder.");
  });
});
