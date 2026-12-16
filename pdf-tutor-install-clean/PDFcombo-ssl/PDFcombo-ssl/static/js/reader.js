import { json } from "./api.js";

const pdfjs = window.pdfjsLib;
if (!pdfjs) throw new Error("PDF.js could not be loaded.");
pdfjs.GlobalWorkerOptions.workerSrc =
  "/vendor/pdfjs/pdf.worker.min.js";

export class PdfReader {
  constructor(onSelection) {
    this.onSelection = onSelection;
    this.document = null;
    this.currentPage = 1;
    this.scale = 1.2;
    this.renderTask = null;
    this.documentId = null;
    this.canvas = document.querySelector("#pdf-canvas");
    this.context = this.canvas.getContext("2d");
    this.textLayer = document.querySelector("#pdf-text-layer");
    this.pageElement = document.querySelector("#pdf-page");
    document.addEventListener("selectionchange", () => this.readSelection());
  }

  async open(documentId, page = 1) {
    if (this.renderTask) this.renderTask.cancel();
    this.documentId = documentId;
    this.document = await pdfjs.getDocument(`/api/documents/${documentId}/file`).promise;
    this.currentPage = Math.max(1, Math.min(page, this.document.numPages));
    await this.render();
  }

  async goTo(page) {
    if (!this.document) return;
    this.currentPage = Math.max(1, Math.min(Number(page) || 1, this.document.numPages));
    await this.render();
  }

  async render() {
    if (!this.document) return;
    if (this.renderTask) this.renderTask.cancel();
    const page = await this.document.getPage(this.currentPage);
    const viewport = page.getViewport({ scale: this.scale });
    const pixelRatio = Math.min(window.devicePixelRatio || 1, 1.5);
    this.canvas.width = Math.floor(viewport.width * pixelRatio);
    this.canvas.height = Math.floor(viewport.height * pixelRatio);
    this.canvas.style.width = `${viewport.width}px`;
    this.canvas.style.height = `${viewport.height}px`;
    this.pageElement.style.width = `${viewport.width}px`;
    this.pageElement.style.height = `${viewport.height}px`;
    this.context.setTransform(pixelRatio, 0, 0, pixelRatio, 0, 0);
    this.textLayer.replaceChildren();
    this.renderTask = page.render({ canvasContext: this.context, viewport });
    try {
      await this.renderTask.promise;
    } catch (error) {
      if (error.name !== "RenderingCancelledException") throw error;
    }
    if (this.document?.numPages && page.pageNumber === this.currentPage) {
      await this.renderText(page, viewport);
    }
  }

  async renderText(page, viewport) {
    const content = await page.getTextContent();
    const styles = content.styles;
    for (const item of content.items) {
      if (!item.str) continue;
      const tx = pdfjs.Util.transform(viewport.transform, item.transform);
      const angle = Math.atan2(tx[1], tx[0]);
      const fontHeight = Math.hypot(tx[2], tx[3]);
      const span = document.createElement("span");
      span.textContent = item.str;
      span.style.left = `${tx[4]}px`;
      span.style.top = `${tx[5] - fontHeight}px`;
      span.style.fontSize = `${fontHeight}px`;
      span.style.fontFamily = styles[item.fontName]?.fontFamily || "sans-serif";
      if (angle) span.style.transform = `rotate(${angle}rad)`;
      this.textLayer.append(span);
    }
  }

  readSelection() {
    const selection = window.getSelection();
    const selected = selection?.toString().trim() || "";
    const pageNumber = selection?.anchorNode?.parentElement?.closest(".pdf-page")
      ? this.currentPage : null;
    this.onSelection(selected, pageNumber);
  }

  async pageText(pageNumber = this.currentPage) {
    return json(`/api/documents/${this.documentId}/pages/${pageNumber}`);
  }
}
