"use client";

import { memo, useCallback, useEffect, useMemo, useRef, useState } from "react";
import * as pdfjs from "pdfjs-dist";
import type { PDFDocumentProxy } from "pdfjs-dist";

const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";
const POLL_INTERVAL_MS = 1000;
const CHUNK_ROW_HEIGHT = 44;
const CHUNK_LIST_HEIGHT = 240;
const CHUNK_OVERSCAN = 4;
const EMPTY_RECTS: number[][] = [];
const EMPTY_EVIDENCE: Evidence[] = [];
const TERMINAL_STATUSES = new Set(["done", "completed", "failed"]);
pdfjs.GlobalWorkerOptions.workerSrc = new URL("pdfjs-dist/build/pdf.worker.min.mjs", import.meta.url).toString();

type AuditStatus = {
  status: string;
  stage: string;
  progress: number;
  skipped_calls?: number;
  incomplete?: boolean;
  incomplete_reasons?: string[];
  error: string | null;
  sentences_found?: number | null;
  sentences_embedded?: number | null;
  embedding_total?: number | null;
  embedding_progress?: number | null;
  extraction_batches_done?: number | null;
  extraction_batches_total?: number | null;
  progress_message?: string | null;
};
type Chunk = { id: string; sentence_id: string; segment_index: number; page_number: number; text: string; bboxes: number[][]; chunk_type: string; table_cells: { row: number; col: number; text: string; bbox: number[] }[]; table_bbox: number[] | null; header_row: number | null };
type PageAnnotations = { page_number: number; chunks: Chunk[] };
type Evidence = { page_number: number; bboxes: number[][]; quote: string };
type Issue = { id: string; type: string; detector: string; severity: string; status: string; title: string; explanation: string; confidence: number; needs_review: boolean; conflicting_span_a: string | null; conflicting_span_b: string | null; evidence: Evidence[] };
type Health = { score: number | null; high: number; med: number; low: number; incomplete?: boolean; incomplete_reasons?: string[]; skipped_calls?: number };

export function AuditWorkspace({ documentId }: { documentId: string }) {
  const [status, setStatus] = useState<AuditStatus | null>(null);
  const [pageNumber, setPageNumber] = useState(1);
  const [pageCount, setPageCount] = useState(0);
  const [pdfDoc, setPdfDoc] = useState<PDFDocumentProxy | null>(null);
  const [pdfError, setPdfError] = useState<string | null>(null);
  const [annotations, setAnnotations] = useState<PageAnnotations | null>(null);
  const [selectedIssue, setSelectedIssue] = useState<Issue | null>(null);
  const [selectedChunk, setSelectedChunk] = useState<string | null>(null);
  const [zoom, setZoom] = useState(1.15);
  const [error, setError] = useState<string | null>(null);
  const [issues, setIssues] = useState<Issue[]>([]);
  const [health, setHealth] = useState<Health | null>(null);
  const [debugOpen, setDebugOpen] = useState(false);
  const [typeFilter, setTypeFilter] = useState("all");
  const [detectorFilter, setDetectorFilter] = useState("all");
  const annotationsCache = useRef<Map<number, PageAnnotations>>(new Map());

  const isDone = status?.status === "done" || status?.status === "completed";
  const showWorkspace = isDone || status?.stage === "semantic";
  const isIncomplete = Boolean(status?.incomplete || (status?.skipped_calls ?? 0) > 0 || health?.incomplete);
  const incompleteReasons = (status?.incomplete_reasons?.length ? status.incomplete_reasons : health?.incomplete_reasons) ?? [];

  useEffect(() => {
    annotationsCache.current.clear();
  }, [documentId]);

  useEffect(() => {
    let alive = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let transientErrors = 0;
    const maxTransientRetries = 5;

    const poll = async () => {
      try {
        const response = await fetch(`${API_URL}/documents/${documentId}/status`);
        if (response.status === 404) {
          if (alive) setError("This document audit was not found.");
          return;
        }
        if (!response.ok) throw new Error(`Could not read audit status (HTTP ${response.status}).`);
        const next = (await response.json()) as AuditStatus;
        if (!alive) return;
        transientErrors = 0;
        setStatus((prev) =>
          prev &&
          prev.status === next.status &&
          prev.stage === next.stage &&
          prev.progress === next.progress &&
          prev.skipped_calls === next.skipped_calls &&
          prev.incomplete === next.incomplete &&
          (prev.incomplete_reasons?.join("|") ?? "") === (next.incomplete_reasons?.join("|") ?? "") &&
          prev.error === next.error &&
          prev.sentences_found === next.sentences_found &&
          prev.sentences_embedded === next.sentences_embedded &&
          prev.embedding_total === next.embedding_total &&
          prev.embedding_progress === next.embedding_progress &&
          prev.extraction_batches_done === next.extraction_batches_done &&
          prev.extraction_batches_total === next.extraction_batches_total &&
          prev.progress_message === next.progress_message
            ? prev
            : next,
        );
        if (next.status === "failed") {
          setError(next.error ?? "The document could not be processed.");
        } else {
          setError(null);
        }
        if (!TERMINAL_STATUSES.has(next.status)) timer = setTimeout(poll, POLL_INTERVAL_MS);
      } catch (reason) {
        if (!alive) return;
        transientErrors += 1;
        if (transientErrors <= maxTransientRetries) {
          setError("Connection to the API was interrupted; retrying…");
          timer = setTimeout(poll, POLL_INTERVAL_MS * 2);
        } else {
          setError(reason instanceof Error ? reason.message : "Could not reach the API.");
        }
      }
    };
    void poll();
    return () => { alive = false; if (timer) clearTimeout(timer); };
  }, [documentId]);

  const refreshIssues = useCallback(async () => {
    const [issueResponse, healthResponse] = await Promise.all([
      fetch(`${API_URL}/documents/${documentId}/issues`),
      fetch(`${API_URL}/documents/${documentId}/health`),
    ]);
    if (!issueResponse.ok || !healthResponse.ok) throw new Error("Could not load audit findings.");
    setIssues((await issueResponse.json()) as Issue[]);
    const nextHealth = (await healthResponse.json()) as Health;
    setHealth(nextHealth);
  }, [documentId]);

  const fileUrl = useMemo(() => `${API_URL}/documents/${documentId}/file`, [documentId]);

  // Preload PDF document as soon as documentId is known so it is ready when audit finishes
  useEffect(() => {
    let alive = true;
    let loadedDoc: PDFDocumentProxy | null = null;
    const loading = pdfjs.getDocument(fileUrl);
    loading.promise
      .then((loaded) => {
        if (!alive) {
          void loaded.destroy();
          return;
        }
        loadedDoc = loaded;
        setPdfDoc(loaded);
        setPageCount(loaded.numPages);
        setPdfError(null);
      })
      .catch(() => {
        if (alive) setPdfError("Could not render this PDF.");
      });
    return () => {
      alive = false;
      void loading.destroy();
      if (loadedDoc) void loadedDoc.destroy();
      setPdfDoc(null);
    };
  }, [fileUrl]);

  useEffect(() => {
    if (!showWorkspace || !debugOpen) return;
    const cached = annotationsCache.current.get(pageNumber);
    if (cached) {
      setAnnotations(cached);
      return;
    }
    const controller = new AbortController();
    setAnnotations(null);
    fetch(`${API_URL}/documents/${documentId}/pages/${pageNumber}/annotations`, { signal: controller.signal })
      .then(async (response) => { if (!response.ok) throw new Error("Page annotations are not available yet."); return (await response.json()) as PageAnnotations; })
      .then((data) => {
        annotationsCache.current.set(pageNumber, data);
        setAnnotations(data);
      })
      .catch((reason: unknown) => { if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : "Could not load annotations."); });
    return () => controller.abort();
  }, [documentId, pageNumber, showWorkspace, debugOpen]);

  useEffect(() => {
    if (!showWorkspace) return;
    void refreshIssues().catch((reason: unknown) => setError(reason instanceof Error ? reason.message : "Could not load issues."));
  }, [showWorkspace, status?.status, status?.stage, refreshIssues]);

  const selectedEvidence = useMemo(() => selectedIssue?.evidence ?? EMPTY_EVIDENCE, [selectedIssue]);
  const viewerPages = useMemo(
    () => (selectedIssue ? [...new Set(selectedEvidence.map((item) => item.page_number))] : [pageNumber]),
    [selectedIssue, selectedEvidence, pageNumber],
  );
  const selectedChunkRects = useMemo(() => {
    if (!selectedChunk || !annotations) return EMPTY_RECTS;
    const chunk = annotations.chunks.find((item) => item.id === selectedChunk);
    return chunk ? chunk.bboxes : EMPTY_RECTS;
  }, [selectedChunk, annotations]);
  const evidenceForCurrentPage = useMemo(
    () => (selectedIssue ? selectedEvidence.filter((item) => item.page_number === pageNumber) : EMPTY_EVIDENCE),
    [selectedIssue, selectedEvidence, pageNumber],
  );
  const visibleIssues = useMemo(
    () => issues.filter((issue) => (typeFilter === "all" || issue.type === typeFilter) && (detectorFilter === "all" || (detectorFilter === "rule" ? issue.detector !== "llm_pair" : issue.detector === detectorFilter))),
    [issues, typeFilter, detectorFilter],
  );
  const pageChanged = useCallback((nextPage: number) => { setPageNumber(nextPage); setSelectedChunk(null); }, []);
  const handleSelectChunk = useCallback((chunkId: string) => { setSelectedChunk(chunkId); }, []);

  async function sendFeedback(issue: Issue, feedback: "confirm" | "false_positive") {
    const response = await fetch(`${API_URL}/issues/${issue.id}/feedback`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ feedback }) });
    if (!response.ok) { setError("Could not save issue feedback."); return; }
    await refreshIssues();
    setSelectedIssue(null);
  }

  function selectIssue(issue: Issue) {
    setSelectedIssue(issue);
    setSelectedChunk(null);
    setPageNumber(issue.evidence[0]?.page_number ?? 1);
  }

  return (
    <main className="workspace-shell">
      <header className="topbar">
        <a className="wordmark" href="/">Prism</a>
        <div className={`health-header ${isIncomplete ? "is-incomplete" : ""}`}>
          <span className="eyebrow">DOCUMENT HEALTH</span>
          {isIncomplete ? <strong>Incomplete</strong> : <strong>{health?.score ?? "—"}<small> / 100</small></strong>}
        </div>
        <div style={{ display: "flex", alignItems: "center", gap: 14 }}>
          <div className="run-state" aria-live="polite">
            <span className={`state-dot ${isDone ? (isIncomplete ? "is-warning" : "is-done") : ""}`} />
            {isDone
              ? isIncomplete
                ? `Audit incomplete (${status?.skipped_calls ?? 0} skipped)`
                : "Audit complete"
              : status?.stage === "semantic"
                ? "Semantic review…"
                : status?.progress_message ?? status?.stage ?? "Starting audit"}
          </div>
          <a className="new-session-link" href="/">+ New session</a>
        </div>
      </header>
      {!showWorkspace ? <section className="progress-card" aria-live="polite"><p className="eyebrow">DOCUMENT INTAKE</p><h1>{status?.status === "failed" ? "This PDF needs attention" : "Reading your document"}</h1><p className="muted">{status?.progress_message ? `${status.progress_message}…` : status?.stage === "embedding" && status.embedding_total != null ? `Embedding ${status.sentences_embedded ?? 0} of ${status.embedding_total} claim sentences (${status.embedding_progress ?? 0}%)…` : (error ?? "Extracting facts and checking the document for inconsistencies.")}</p><div className="progress-track"><div style={{ width: `${status?.progress ?? 4}%` }} /></div><div className="stage-list"><span className={status?.stage === "parsing" ? "active" : "complete"}>01 Parse</span><span className={status?.stage === "embedding" ? "active" : status?.stage === "extracting" || status?.stage === "checking" || showWorkspace ? "complete" : ""}>02 Embed</span><span className={status?.stage === "extracting" ? "active" : status?.stage === "checking" || showWorkspace ? "complete" : ""}>03 Extract facts</span><span className={status?.stage === "checking" ? "active" : showWorkspace ? "complete" : ""}>04 Rules</span><span className={status?.stage === "semantic" ? "active" : isDone ? "complete" : ""}>05 Semantic review</span></div>{status?.status === "failed" && <a className="text-link" href="/">Choose another PDF</a>}</section> : (
        <section className="audit-layout">
          <PdfViewer
            pdfDoc={pdfDoc}
            pdfError={pdfError}
            pageNumber={pageNumber}
            pageCount={pageCount}
            zoom={zoom}
            viewerPages={viewerPages}
            selectedIssueId={selectedIssue?.id ?? null}
            selectedIssueTitle={selectedIssue?.title ?? null}
            selectedEvidence={selectedEvidence}
            selectedChunkRects={selectedChunkRects}
            evidenceForCurrentPage={evidenceForCurrentPage}
            onPageChange={pageChanged}
            onZoomChange={setZoom}
          />
          <aside className="issues-panel" aria-label="Document issues">
            <div className="panel-heading">
              <p className="eyebrow">RED-PEN REVIEW</p>
              <h2>Issues</h2>
              <span>{visibleIssues.length} of {issues.length} findings · {health?.high ?? 0} high</span>
            </div>
            {isIncomplete && (
              <div className="audit-banner is-warning" role="alert">
                <strong>Incomplete audit</strong>
                <p>Some AI checks did not finish, so this report cannot confirm the document passed.</p>
                {incompleteReasons.length > 0 && (
                  <ul>
                    {incompleteReasons.map((reason, idx) => <li key={idx}>{reason}</li>)}
                  </ul>
                )}
              </div>
            )}
            <div className="issue-filters"><label>Type<select value={typeFilter} onChange={(event) => setTypeFilter(event.target.value)}><option value="all">All types</option>{[...new Set(issues.map((issue) => issue.type))].map((type) => <option key={type} value={type}>{type.replaceAll("_", " ")}</option>)}</select></label><label>Detector<select value={detectorFilter} onChange={(event) => setDetectorFilter(event.target.value)}><option value="all">All detectors</option><option value="rule">Rule-based</option><option value="llm_pair">AI-judged</option></select></label></div>
            {error && <p className="form-error" role="alert">{error}</p>}
            {visibleIssues.length === 0 ? (
              <p className="empty-note">
                {issues.length
                  ? "No findings match these filters."
                  : isIncomplete
                    ? "No issues were found in the checks that ran, but this audit is incomplete so unverified errors may remain."
                    : "No issues were found. The document passed the current checks."}
              </p>
            ) : <ol className="issue-list">{visibleIssues.map((issue) => <li key={issue.id}><article className={`issue-card ${selectedIssue?.id === issue.id ? "selected" : ""}`}><button className="issue-select" type="button" onClick={() => selectIssue(issue)}><span className={`severity-tag ${issue.severity}`}>{issue.severity}</span><span className="issue-title">{issue.title}</span><span className="issue-meta"><span>{issue.detector === "llm_pair" ? "AI-judged" : "Rule-based"}</span><span>{Math.round(issue.confidence * 100)}% confidence</span>{issue.needs_review && <strong>Needs review</strong>}</span><span className="issue-explanation">{issue.explanation}</span>{issue.detector === "llm_pair" ? <span className="semantic-quotes">{issue.evidence.slice(0, 2).map((item, index) => <span key={`${issue.id}-${index}`}><small>Page {item.page_number}</small><q>{renderQuoteWithSpan(item.quote, index === 0 ? issue.conflicting_span_a : issue.conflicting_span_b)}</q></span>)}</span> : <span className="issue-evidence-quotes">{issue.evidence.map((item, index) => <span key={`${issue.id}-${index}`}>p. {item.page_number}: “{item.quote}”</span>)}</span>}</button>{issue.status === "open" ? <div className="feedback-actions"><button type="button" onClick={() => void sendFeedback(issue, "confirm")}>Confirm</button><button type="button" onClick={() => void sendFeedback(issue, "false_positive")}>False positive</button></div> : <p className="issue-status">Marked {issue.status.replace("_", " ")}</p>}</article></li>)}</ol>}
            <button className="debug-toggle" type="button" aria-expanded={debugOpen} onClick={() => setDebugOpen((open) => !open)}>{debugOpen ? "Hide" : "Show"} chunk debug panel</button>
            {debugOpen && <VirtualizedChunkList chunks={annotations?.chunks ?? []} selectedChunk={selectedChunk} onSelectChunk={handleSelectChunk} />}
          </aside>
        </section>
      )}
    </main>
  );
}

const PdfViewer = memo(function PdfViewer({
  pdfDoc,
  pdfError,
  pageNumber,
  pageCount,
  zoom,
  viewerPages,
  selectedIssueId,
  selectedIssueTitle,
  selectedEvidence,
  selectedChunkRects,
  evidenceForCurrentPage,
  onPageChange,
  onZoomChange,
}: {
  pdfDoc: PDFDocumentProxy | null;
  pdfError: string | null;
  pageNumber: number;
  pageCount: number;
  zoom: number;
  viewerPages: number[];
  selectedIssueId: string | null;
  selectedIssueTitle: string | null;
  selectedEvidence: Evidence[];
  selectedChunkRects: number[][];
  evidenceForCurrentPage: Evidence[];
  onPageChange: (page: number) => void;
  onZoomChange: (zoom: number) => void;
}) {
  return (
    <div className="viewer-column">
      <div className="document-heading">
        <div>
          <p className="eyebrow">PDF PROOF</p>
          <h1>{selectedIssueTitle ?? "Audit findings"}</h1>
        </div>
        <div className="viewer-controls">
          <button type="button" onClick={() => onPageChange(Math.max(1, pageNumber - 1))} disabled={pageNumber <= 1}>←</button>
          <span>Page <b>{pageNumber}</b>{pageCount ? ` / ${pageCount}` : ""}</span>
          <button type="button" onClick={() => onPageChange(Math.min(pageCount || pageNumber + 1, pageNumber + 1))} disabled={pageCount > 0 && pageNumber >= pageCount}>→</button>
          <label className="zoom-control">Zoom <input aria-label="PDF zoom" type="range" min="0.7" max="2" step="0.05" value={zoom} onChange={(event) => onZoomChange(Number(event.target.value))} /></label>
        </div>
      </div>
      {selectedIssueId && (
        <div className="linked-evidence" aria-live="polite">
          {selectedEvidence.map((item, index) => (
            <button type="button" key={`${selectedIssueId}-${index}`} className={item.page_number === pageNumber ? "active" : ""} onClick={() => onPageChange(item.page_number)}>
              <span>Evidence {index + 1} · p. {item.page_number}</span>
              <q>{item.quote}</q>
            </button>
          ))}
        </div>
      )}
      <div className={selectedIssueId ? "issue-page-stack" : ""}>
        {viewerPages.map((visiblePage) => {
          const isCurrentPage = visiblePage === pageNumber;
          return (
            <PdfPage
              key={visiblePage}
              pdf={pdfDoc}
              pdfError={pdfError}
              pageNumber={visiblePage}
              zoom={zoom}
              isCurrentPage={isCurrentPage}
              selectedChunkRects={isCurrentPage ? selectedChunkRects : EMPTY_RECTS}
              evidence={isCurrentPage ? evidenceForCurrentPage : EMPTY_EVIDENCE}
            />
          );
        })}
      </div>
      {selectedEvidence.length > 1 && <p className="connector-note">Linked evidence {selectedEvidence.map((item) => `p. ${item.page_number}`).join(" ↔ ")}</p>}
    </div>
  );
});

const VirtualizedChunkList = memo(function VirtualizedChunkList({
  chunks,
  selectedChunk,
  onSelectChunk,
}: {
  chunks: Chunk[];
  selectedChunk: string | null;
  onSelectChunk: (chunkId: string) => void;
}) {
  const [scrollTop, setScrollTop] = useState(0);
  const startIndex = Math.max(0, Math.floor(scrollTop / CHUNK_ROW_HEIGHT) - CHUNK_OVERSCAN);
  const endIndex = Math.min(chunks.length, Math.ceil((scrollTop + CHUNK_LIST_HEIGHT) / CHUNK_ROW_HEIGHT) + CHUNK_OVERSCAN);
  const visibleChunks = chunks.slice(startIndex, endIndex);

  return (
    <div
      className="debug-list"
      style={{ height: CHUNK_LIST_HEIGHT }}
      onScroll={(event) => setScrollTop(event.currentTarget.scrollTop)}
    >
      <div style={{ height: chunks.length * CHUNK_ROW_HEIGHT, position: "relative" }}>
        {visibleChunks.map((chunk, offset) => {
          const index = startIndex + offset;
          return (
            <button
              type="button"
              key={chunk.id}
              className={selectedChunk === chunk.id ? "selected" : ""}
              style={{ position: "absolute", top: index * CHUNK_ROW_HEIGHT, left: 0, right: 0, height: CHUNK_ROW_HEIGHT }}
              onClick={() => onSelectChunk(chunk.id)}
              title={`${chunk.chunk_type}: ${chunk.text}`}
            >
              {chunk.chunk_type}: {chunk.text}
            </button>
          );
        })}
      </div>
    </div>
  );
});

function renderQuoteWithSpan(quote: string, span: string | null) {
  if (!span) return quote;
  const start = quote.toLocaleLowerCase().indexOf(span.toLocaleLowerCase());
  if (start < 0) return quote;
  return <>{quote.slice(0, start)}<mark>{quote.slice(start, start + span.length)}</mark>{quote.slice(start + span.length)}</>;
}

const PdfPage = memo(function PdfPage({
  pdf,
  pdfError,
  pageNumber,
  zoom,
  isCurrentPage,
  selectedChunkRects,
  evidence,
}: {
  pdf: PDFDocumentProxy | null;
  pdfError: string | null;
  pageNumber: number;
  zoom: number;
  isCurrentPage: boolean;
  selectedChunkRects: number[][];
  evidence: Evidence[];
}) {
  const containerRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const [isVisible, setIsVisible] = useState(false);
  const [renderError, setRenderError] = useState<string | null>(null);

  useEffect(() => {
    const target = containerRef.current;
    if (!target) return;
    if (typeof IntersectionObserver === "undefined") {
      setIsVisible(true);
      return;
    }
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting)) {
          setIsVisible(true);
          observer.disconnect();
        }
      },
      { rootMargin: "200px" },
    );
    observer.observe(target);
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    if (!pdf || !isVisible || !canvasRef.current) return;
    let alive = true;
    let cancelRender: (() => void) | undefined;
    const render = async () => {
      try {
        const page = await pdf.getPage(pageNumber);
        const viewport = page.getViewport({ scale: zoom });
        const canvas = canvasRef.current;
        if (!canvas || !alive) return;
        const context = canvas.getContext("2d");
        if (!context) return;
        canvas.width = Math.ceil(viewport.width);
        canvas.height = Math.ceil(viewport.height);
        canvas.style.width = `${viewport.width}px`;
        canvas.style.height = `${viewport.height}px`;
        const task = page.render({ canvasContext: context, viewport });
        cancelRender = () => task.cancel();
        await task.promise;
        if (alive) setRenderError(null);
      } catch {
        if (alive) setRenderError("Could not render this PDF page.");
      }
    };
    void render();
    return () => { alive = false; cancelRender?.(); };
  }, [pdf, isVisible, pageNumber, zoom]);

  const activeError = pdfError ?? renderError;
  return (
    <div ref={containerRef} className="pdf-stage">
      {activeError ? <p className="empty-note">{activeError}</p> : !pdf ? <p className="muted">Loading PDF…</p> : !isVisible ? <p className="muted">Waiting to render page {pageNumber}…</p> : null}
      <div className="pdf-page-wrap" style={{ display: pdf && isVisible && !activeError ? "block" : "none" }}>
        <canvas ref={canvasRef} aria-label={`PDF page ${pageNumber}`} />
        {isCurrentPage && (selectedChunkRects.length > 0 || evidence.length > 0) && (
          <div className="highlight-layer" aria-hidden="true">
            {selectedChunkRects.map((bbox, index) => (
              <span
                key={`selected-chunk-${index}`}
                className="highlight-rect is-selected"
                style={{ left: `${bbox[0] * 100}%`, top: `${bbox[1] * 100}%`, width: `${(bbox[2] - bbox[0]) * 100}%`, height: `${(bbox[3] - bbox[1]) * 100}%` }}
              />
            ))}
            {evidence.flatMap((item, evidenceIndex) =>
              item.bboxes.map((bbox, boxIndex) => (
                <span
                  key={`evidence-${evidenceIndex}-${boxIndex}`}
                  className="evidence-rect"
                  style={{ left: `${bbox[0] * 100}%`, top: `${bbox[1] * 100}%`, width: `${(bbox[2] - bbox[0]) * 100}%`, height: `${(bbox[3] - bbox[1]) * 100}%` }}
                />
              )),
            )}
            {evidence.length > 1 && (
              <svg className="issue-connector" viewBox="0 0 1000 1000">
                {evidence.slice(1).map((item, index) => {
                  const first = evidence[0].bboxes[0];
                  const next = item.bboxes[0];
                  if (!first || !next) return null;
                  return <line key={`link-${index}`} x1={((first[0] + first[2]) / 2) * 1000} y1={((first[1] + first[3]) / 2) * 1000} x2={((next[0] + next[2]) / 2) * 1000} y2={((next[1] + next[3]) / 2) * 1000} />;
                })}
              </svg>
            )}
          </div>
        )}
      </div>
    </div>
  );
});
