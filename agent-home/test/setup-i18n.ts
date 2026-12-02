import { setFallbackMessages } from "@/i18n/client";
import { readLocaleFiles } from "@/i18n/load";

setFallbackMessages(readLocaleFiles("en"));

// jsdom lacks the browser observers React Flow (@xyflow/react) mounts — stub
// them so the atlas canvas renders in render tests.
if (typeof globalThis.ResizeObserver === "undefined") {
  class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
  }
  globalThis.ResizeObserver = ResizeObserverStub as unknown as typeof ResizeObserver;
}
if (typeof globalThis.DOMMatrixReadOnly === "undefined") {
  class DOMMatrixReadOnlyStub {
    m22 = 1;
    static fromMatrix(): DOMMatrixReadOnlyStub {
      return new DOMMatrixReadOnlyStub();
    }
  }
  globalThis.DOMMatrixReadOnly =
    DOMMatrixReadOnlyStub as unknown as typeof DOMMatrixReadOnly;
}
