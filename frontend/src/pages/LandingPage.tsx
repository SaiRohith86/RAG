import { useCallback, useEffect, useRef, useState, type PointerEvent as RPE, type ReactNode } from "react";
import { ChartIcon, CheckIcon, DocIcon, SearchIcon, UploadIcon } from "../components/Icons";

/**
 * Public landing page — pin-to-pin port of the approved preview
 * (enterprise-rag-landing-preview): same layout, scale, colours, copy and
 * motion values. Only deviation: preview toast CTAs are wired to real
 * sign-in (header Sign in / Open workspace reach login + Google).
 * Preview has no dark variant, so the landing always renders light.
 */
const reduced = () => typeof window !== "undefined" && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

function useReveal<T extends HTMLElement>() {
  const ref = useRef<T | null>(null);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    if (reduced() || !("IntersectionObserver" in window)) { el.classList.add("in"); return; }
    const io = new IntersectionObserver((es) => es.forEach((e) => e.isIntersecting && (el.classList.add("in"), io.disconnect())), { threshold: 0.05, rootMargin: "0px 0px 18% 0px" });
    io.observe(el);
    const fallback = setTimeout(() => el.classList.add("in"), 1600);
    return () => { io.disconnect(); clearTimeout(fallback); };
  }, []);
  return ref;
}

function useCount(target: number, run: boolean, dur = 1600) {
  const [v, setV] = useState(0);
  useEffect(() => {
    if (!run) { setV(0); return; }
    if (reduced()) { setV(target); return; }
    let raf = 0; const start = performance.now();
    const tick = (now: number) => { const p = Math.min(1, (now - start) / dur); setV(target * (1 - Math.pow(1 - p, 4))); if (p < 1) raf = requestAnimationFrame(tick); };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [run, target, dur]);
  return v;
}

const Arrow = () => (<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M4 12h15M13 6l6 6-6 6" /></svg>);
const Lock = ({ size = 14 }: { size?: number }) => (<svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.1" strokeLinecap="round" aria-hidden="true"><rect x="5" y="11" width="14" height="9" rx="2" /><path d="M8 11V8a4 4 0 0 1 8 0v3" /></svg>);

function Retrieval() {
  const [cycle, setCycle] = useState(0);
  const [stage, setStage] = useState(0); // 0 idle, 1 scan, 2 answer
  const [chunk, setChunk] = useState(false);
  const [tilt, setTilt] = useState("");
  const [scoresRun, setScoresRun] = useState(false);
  const faith = useCount(1, scoresRun, 650);
  const rel = useCount(0.94, scoresRun, 650);
  useEffect(() => {
    setChunk(false); setScoresRun(false);
    if (reduced()) { setStage(2); setScoresRun(true); return; }
    setStage(0);
    const t = [setTimeout(() => setStage(1), 380), setTimeout(() => setStage(2), 1000), setTimeout(() => setScoresRun(true), 1350)];
    return () => t.forEach(clearTimeout);
  }, [cycle]);
  const move = (e: RPE<HTMLDivElement>) => {
    if (reduced() || e.pointerType !== "mouse") return;
    const r = e.currentTarget.getBoundingClientRect();
    const x = (e.clientX - r.left) / r.width, y = (e.clientY - r.top) / r.height;
    setTilt(`rotateY(${(x - 0.5) * 7}deg) rotateX(${(0.5 - y) * 7}deg)`);
    e.currentTarget.style.setProperty("--mx", `${x * 100}%`);
    e.currentTarget.style.setProperty("--my", `${y * 100}%`);
    const zone = e.currentTarget.parentElement;
    zone?.querySelectorAll<HTMLElement>(".lp-chip").forEach((c) => {
      const d = Number(c.dataset.depth || 0);
      c.style.translate = `${(x - 0.5) * d}px ${(y - 0.5) * d}px`;
    });
  };
  const leave = (e: RPE<HTMLDivElement>) => {
    setTilt("");
    e.currentTarget.parentElement?.querySelectorAll<HTMLElement>(".lp-chip").forEach((c) => { c.style.translate = ""; });
  };
  return (
    <div className="lp-preview-zone">
      <div className="lp-preview" style={{ transform: tilt || undefined }} onPointerMove={move} onPointerLeave={leave}>
        <div className="lp-preview-head">
          <span>VERIFIED RETRIEVAL PREVIEW</span>
          <span className="lp-score"><i />Faithfulness {faith.toFixed(2)}</span>
        </div>
        <p key={`q${cycle}`} className="lp-q">What is the sequence-to-vector architecture in an RNN?</p>
        {stage === 1 && <div className="lp-scan" aria-live="polite"><span>Searching example corpus · fusing vector + BM25</span><span className="lp-scan-bar"><i /></span></div>}
        {stage >= 2 && (
          <div key={`a${cycle}`} className="lp-answer">
            <p>A sequence-to-vector RNN processes an input sequence step by step and outputs a single fixed-length representation from its final hidden state
              <button type="button" className={`lp-cite ${chunk ? "on" : ""}`} aria-expanded={chunk} aria-label="Show source chunk 1" onClick={() => setChunk((v) => !v)}>1</button>.</p>
            <div className={`lp-drawer ${chunk ? "open" : ""}`}>
              <div><b>Source chunk — Unit 5 ANN.pdf, page 2.</b> “10. What is the purpose of the sequence-to-vector architecture in an RNN? a) To process an input sequence and produce a fixed-length representation…”</div>
            </div>
            <div className="lp-src"><DocIcon width={17} height={17} /> Unit 5 ANN.pdf <span className="lp-mono">p. 2 · {rel.toFixed(2)}</span></div>
            <div className="lp-rel"><i style={{ width: scoresRun ? "94%" : "0%" }} /></div>
          </div>
        )}
        <div className="lp-preview-foot">
          <button type="button" className="lp-replay" onClick={() => setCycle((c) => c + 1)}>↻ Replay retrieval</button>
          <span>Tap the 1 citation to inspect the chunk</span>
        </div>
      </div>
      <div className="lp-chip lp-chip1" data-depth="18" aria-hidden="true"><span className="lp-chip-icon"><DocIcon width={16} height={16} /></span><span>Unit 5 ANN.pdf<small>example · 663 chunks indexed</small></span></div>
      <div className="lp-chip lp-chip2" data-depth="-24" aria-hidden="true"><span className="lp-chip-icon"><SearchIcon width={16} height={16} /></span><span>Hybrid search<small>vector + BM25 · reranked</small></span></div>
      <div className="lp-chip lp-chip3" data-depth="14" aria-hidden="true"><span className="lp-chip-icon"><CheckIcon width={16} height={16} /></span><span>Page-level citation<small>p. 2 · relevance 0.94</small></span></div>
    </div>
  );
}

type Row = [string, string, number, string];
const DECK: { num: string; tag: string; title: string; body: string; tags: string[]; rows?: Row[]; lock?: boolean }[] = [
  { num: "01 / 04", tag: "RETRIEVAL", title: "Semantic + BM25 fusion", body: "Dense embeddings and exact keyword matching are fused and reranked, so technical acronyms, part numbers, and exact phrases are never missed.", tags: ["Vector search", "BM25", "Reranking"], rows: [["Vector similarity", "dense embeddings", 88, "0.88"], ["BM25 keyword match", "exact terms & acronyms", 76, "0.76"], ["Fused + reranked", "final relevance", 94, "0.94"]] },
  { num: "02 / 04", tag: "CITATIONS", title: "Side-by-side source drawer", body: "Click any inline citation pill to inspect the exact retrieved chunk, its page number, and its relevance score — without leaving the conversation.", tags: ["Page-level", "Exact chunk", "Relevance score"], rows: [["Unit 5 ANN.pdf", "page 2 · encoder–decoder", 94, "0.94"], ["Architecture notes.md", "section 4 · hidden states", 81, "0.81"], ["Training guide.docx", "page 11 · sequence models", 67, "0.67"]] },
  { num: "03 / 04", tag: "DEPLOYMENT", title: "Local or OpenAI-compatible", body: "Run completely air-gapped with Ollama on your own hardware, or point the same workspace at any OpenAI-compatible API endpoint.", tags: ["Ollama", "Air-gapped", "Any endpoint"], rows: [["Local model · Ollama", "documents never leave the machine", 100, "ON"], ["OpenAI-compatible API", "swap providers, keep the workspace", 72, "READY"], ["Shared company library", "admin-governed, team-visible", 86, "ON"]] },
  { num: "04 / 04", tag: "PRIVACY", title: "Owner-only private workspaces", body: "Private uploads and chat histories stay visible only to you. Admins see aggregate counts and quality scores — never your private content.", tags: ["Owner-only", "RBAC", "Shared library"], lock: true },
];

function Deck() {
  const [index, setIndex] = useState(0);
  const [paused, setPaused] = useState(false);
  const [drag, setDrag] = useState(0);
  const [width, setWidth] = useState(900);
  const ref = useRef<HTMLDivElement | null>(null);
  const startX = useRef<number | null>(null);
  const n = DECK.length;
  const go = useCallback((i: number) => setIndex(((i % n) + n) % n), [n]);
  useEffect(() => {
    const el = ref.current; if (!el) return;
    const ro = new ResizeObserver(() => setWidth(el.clientWidth));
    ro.observe(el); setWidth(el.clientWidth);
    return () => ro.disconnect();
  }, []);
  useEffect(() => {
    if (paused || reduced()) return;
    const t = setInterval(() => setIndex((i) => (i + 1) % n), 4600);
    return () => clearInterval(t);
  }, [paused, index, n]);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === "ArrowRight") go(index + 1); if (e.key === "ArrowLeft") go(index - 1); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [go, index]);
  const step = Math.min(62, width * 0.085);
  return (
    <div onMouseEnter={() => setPaused(true)} onMouseLeave={() => setPaused(false)} onFocus={() => setPaused(true)} onBlur={() => setPaused(false)}>
      <div ref={ref} className="lp-deck" role="group" aria-roledescription="carousel" aria-label="Product features"
        onPointerDown={(e) => { startX.current = e.clientX; setPaused(true); (e.target as HTMLElement).setPointerCapture?.(e.pointerId); }}
        onPointerMove={(e) => { if (startX.current !== null) setDrag(e.clientX - startX.current); }}
        onPointerUp={() => { if (drag < -70) go(index + 1); else if (drag > 70) go(index - 1); startX.current = null; setDrag(0); setPaused(false); }}
        onPointerCancel={() => { startX.current = null; setDrag(0); setPaused(false); }}>
        {DECK.map((f, i) => {
          let off = (i - index + n) % n; if (off > n / 2) off -= n;
          const abs = Math.abs(off); const active = off === 0;
          const x = off * step + (active ? drag : 0);
          const rot = off * 5 + (active ? drag / 28 : 0);
          return (
            <article key={f.title} aria-hidden={!active} className={`lp-card lp-dc${i + 1} ${active ? "active" : ""}`}
              style={{ transform: `translateX(${x}px) translateY(${abs * 22}px) rotate(${rot}deg) scale(${1 - abs * 0.07})`, opacity: abs > 2 ? 0 : 1 - abs * 0.32, zIndex: 20 - abs, pointerEvents: active ? "auto" : "none", transition: startX.current !== null ? "none" : undefined }}
              onPointerMove={(e) => { const r = e.currentTarget.getBoundingClientRect(); e.currentTarget.style.setProperty("--mx", `${((e.clientX - r.left) / r.width) * 100}%`); e.currentTarget.style.setProperty("--my", `${((e.clientY - r.top) / r.height) * 100}%`); }}>
              <div>
                <p className="lp-card-num">{f.num} · {f.tag}</p>
                <h3>{f.title}</h3>
                <p className="lp-card-body">{f.body}</p>
                <div className="lp-tags">{f.tags.map((t) => <span key={t}>{t}</span>)}</div>
              </div>
              <div className="lp-visual">
                {f.lock ? (
                  <div className="lp-lock-wrap"><div className="lp-lock-ring"><div className="lp-lock-core"><Lock size={32} /></div></div><p>Your documents. Your workspace. Only yours.</p></div>
                ) : (
                  <div className="lp-mini">
                    {f.rows!.map(([label, small, pct, val]) => (
                      <div className="lp-mini-row" key={label}>
                        <div className="lp-mini-grow"><span>{label}</span><small>{small}</small>
                          <span className="lp-mini-bar"><i style={{ width: active ? `${pct}%` : "0%" }} /></span></div>
                        <span className="lp-mono">{val}</span>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </article>
          );
        })}
      </div>
      <div className="lp-deck-progress"><i key={index} style={{ animationPlayState: paused || reduced() ? "paused" : "running" }} /></div>
      <div className="lp-deck-controls">
        <button type="button" aria-label="Previous feature" onClick={() => go(index - 1)}>←</button>
        <div className="lp-dots">{DECK.map((f, i) => (
          <button key={f.title} type="button" aria-label={`Show feature: ${f.title}`} aria-current={i === index} className={i === index ? "on" : ""} onClick={() => go(i)}><i /></button>
        ))}</div>
        <button type="button" aria-label="Next feature" onClick={() => go(index + 1)}>→</button>
      </div>
      <p className="lp-deck-hint">DRAG OR SWIPE THE CARDS · AUTO-ADVANCES</p>
    </div>
  );
}

const MARQUEE: [string, string][] = [["PDF · TXT · Markdown · DOCX", "4 formats"], ["Hybrid vector + BM25", "fused"], ["Page-level citations", "p. 2"], ["Faithfulness scoring", "1.00"], ["Admin trace filtering", "live"], ["Owner-only workspaces", "RBAC"], ["Ollama local models", "air-gapped"], ["Knowledge-gap detection", "flagged"]];

function Stat({ label, value, dec, suffix, note, run }: { label: string; value: number; dec: number; suffix?: ReactNode; note: ReactNode; run: boolean }) {
  const v = useCount(value, run, 1600);
  return (<div className="lp-stat"><p className="lp-stat-label">{label}</p><p className="lp-stat-big">{v.toFixed(dec)}{suffix}</p><p className="lp-stat-note">{note}</p></div>);
}

export default function LandingPage({ onSignIn }: { onSignIn: () => void; onRegister: () => void }) {
  const deckRef = useReveal<HTMLDivElement>();
  const obsRef = useReveal<HTMLDivElement>();
  const privRef = useReveal<HTMLDivElement>();
  const ctaRef = useReveal<HTMLDivElement>();
  const [statsRun, setStatsRun] = useState(false);
  const statsRef = useRef<HTMLDivElement | null>(null);
  const [progress, setProgress] = useState(0);
  useEffect(() => {
    const el = statsRef.current; if (!el) return;
    const io = new IntersectionObserver((es) => es.forEach((e) => e.isIntersecting && (setStatsRun(true), io.disconnect())), { threshold: 0.5 });
    io.observe(el); return () => io.disconnect();
  }, []);
  const scrollTo = (id: string) => document.getElementById(id)?.scrollIntoView({ behavior: reduced() ? "auto" : "smooth" });
  return (
    <div className="lp" onScroll={(e) => { const el = e.currentTarget; setProgress(el.scrollTop / Math.max(1, el.scrollHeight - el.clientHeight) * 100); }}>
      <div className="lp-progress" style={{ width: `${progress}%` }} aria-hidden="true" />
      <header className="lp-header"><div className="lp-wrap lp-nav">
        <button type="button" className="lp-brand" onClick={() => scrollTo("top")} aria-label="Enterprise RAG home">
          <span className="lp-mark"><DocIcon width={20} height={20} /></span>
          <span><b>Enterprise RAG</b><small>Knowledge assistant</small></span>
        </button>
        <nav className="lp-nav-links" aria-label="Landing">
          <button type="button" onClick={() => scrollTo("retrieval")}>Retrieval</button>
          <button type="button" onClick={() => scrollTo("observability")}>Observability</button>
          <button type="button" onClick={() => scrollTo("privacy")}>Privacy</button>
        </nav>
        <div className="lp-nav-cta">
          <button type="button" className="lp-signin" onClick={onSignIn}>Sign in</button>
          <button type="button" className="lp-btn lp-btn-primary lp-btn-sm" onClick={onSignIn}>Open workspace</button>
        </div>
      </div></header>

      <section id="top" className="lp-hero">
        <div className="lp-hero-dots" aria-hidden="true" /><div className="lp-wash" aria-hidden="true" /><div className="lp-wash2" aria-hidden="true" />
        <div className="lp-ring lp-ring1" aria-hidden="true" /><div className="lp-ring lp-ring2" aria-hidden="true" />
        <div className="lp-wrap lp-hero-grid">
          <div>
            <p className="lp-pill lp-fade d1"><Lock /> Private by design · Ollama &amp; OpenAI-compatible <i /></p>
            <h1 className="lp-h1">
              <span className="lp-line"><span>Answers from your</span></span>
              <span className="lp-line"><span>company's documents,</span></span>
              <span className="lp-line"><span>with <span className="lp-hl">sources<svg viewBox="0 0 200 10" preserveAspectRatio="none" aria-hidden="true"><path d="M3 7 C60 2,140 2,197 6" /></svg></span> you can check.</span></span>
            </h1>
            <p className="lp-lede lp-fade d2">Query PDF, TXT, Markdown, and DOCX knowledge bases with hybrid vector + BM25 search, inspect page-level citations side by side, and monitor answer faithfulness across every team conversation.</p>
            <div className="lp-ctas lp-fade d3">
              <button type="button" className="lp-btn lp-btn-primary" onClick={onSignIn}>Launch chat workspace <Arrow /></button>
              <button type="button" className="lp-btn lp-btn-ghost" onClick={() => scrollTo("observability")}>View admin traces</button>
            </div>
            <div className="lp-proof lp-fade d4">
              {["No answer without a source", "Runs fully on your infrastructure", "Owner-only private uploads"].map((t) => <span key={t}><CheckIcon width={16} height={16} />{t}</span>)}
            </div>
          </div>
          <Retrieval />
        </div>
      </section>

      <div className="lp-marquee" aria-hidden="true"><div className="lp-marquee-track">
        {[...MARQUEE, ...MARQUEE].map(([t, m], i) => <span key={i} className="lp-marquee-item"><CheckIcon width={15} height={15} />{t}<span className="lp-mono">{m}</span></span>)}
      </div></div>

      <section id="retrieval" className="lp-section lp-retrieval"><div className="lp-wrap">
        <div ref={deckRef} className="lp-rv-l">
          <div className="lp-deck-head">
            <div>
              <p className="lp-eyebrow">Hybrid retrieval</p>
              <h2 className="lp-h2">Built for technical<br />accuracy, not guesswork.</h2>
              <p className="lp-sub">When a question isn't covered by your indexed documents, Enterprise RAG says so explicitly instead of hallucinating. Swipe through how it works.</p>
            </div>
            <button type="button" className="lp-btn lp-btn-ghost" onClick={() => scrollTo("privacy")}>See privacy model <Arrow /></button>
          </div>
          <Deck />
        </div>
      </div></section>

      <section id="observability" className="lp-section lp-obs"><div className="lp-ring lp-obs-ring" aria-hidden="true" /><div className="lp-wrap lp-obs-grid">
        <div ref={statsRef}>
          <div className="lp-stat-grid">
            <Stat label="AVG FAITHFULNESS" value={0.89} dec={2} note={<>relevancy <span className="lp-mono">0.84</span></>} run={statsRun} />
            <Stat label="INDEXED CORPUS" value={663} dec={0} note="searchable chunks" run={statsRun} />
            <Stat label="SATISFACTION" value={100} dec={0} suffix={<span className="lp-unit">%</span>} note="thumbs-up feedback" run={statsRun} />
            <div className="lp-stat"><p className="lp-stat-label">ACCESS CONTROL</p><p className="lp-stat-big">RBAC</p><p className="lp-stat-note">shared &amp; admin scopes</p></div>
          </div>
          <p className="lp-example-note">ⓘ Example workspace metrics — your live numbers appear in the admin console.</p>
        </div>
        <div ref={obsRef} className="lp-rv-r">
          <p className="lp-eyebrow">Admin observability</p>
          <h2 className="lp-h2">Every answer scored for faithfulness, relevancy, precision, and recall.</h2>
          <p className="lp-sub">Spot knowledge gaps, filter slow queries or low-faithfulness traces, and manage document indexing scopes from one unified admin console.</p>
          <div className="lp-trace-card">
            {([["Sequence-to-vector RNN architecture", "Unit 5 ANN.pdf · p. 2", "faithful 1.00", true], ["Hybrid search fusion weights", "Retrieval design notes", "faithful 0.92", true], ["Leave policy for contractors", "knowledge gap flagged", "no source", false]] as [string, string, string, boolean][]).map(([q, s, b, good]) => (
              <div className="lp-trace" key={q}><div className="lp-trace-q">{q}<small>{s}</small></div><span className={`lp-badge ${good ? "good" : "low"}`}>{b}</span></div>
            ))}
          </div>
          <div className="lp-obs-cta"><button type="button" className="lp-btn lp-btn-primary" onClick={onSignIn}>Explore document library <Arrow /></button></div>
        </div>
      </div></section>

      <section id="privacy" className="lp-section"><div className="lp-wrap">
        <div ref={privRef} className="lp-rv">
          <div className="lp-priv-head">
            <p className="lp-eyebrow">Privacy</p>
            <h2 className="lp-h2">Private by design,<br />not by promise.</h2>
            <p className="lp-sub">The workspace is built so private material stays private — even from administrators — while the shared company library stays easy to govern.</p>
          </div>
          <div className="lp-priv-grid">
            {[
              { icon: <Lock size={24} />, title: "Owner-only by default", body: "Anything you upload privately is visible only to your account. There is no admin override that opens another user's private documents or questions." },
              { icon: <ChartIcon width={24} height={24} />, title: "Admins see scores, not content", body: "Observability runs on aggregates: faithfulness, relevancy, latency, and knowledge gaps. Quality stays measurable without exposing private material." },
              { icon: <UploadIcon width={24} height={24} />, title: "Your infrastructure", body: "Run the model locally with Ollama and keep documents on machines you control — or connect an OpenAI-compatible endpoint when you choose to." },
            ].map((c) => (
              <article key={c.title} className="lp-priv-card"
                onPointerMove={(e) => { if (reduced()) return; const r = e.currentTarget.getBoundingClientRect(); const x = (e.clientX - r.left) / r.width, y = (e.clientY - r.top) / r.height; e.currentTarget.style.transform = `perspective(900px) rotateY(${(x - 0.5) * 6}deg) rotateX(${(0.5 - y) * 6}deg)`; e.currentTarget.style.setProperty("--mx", `${x * 100}%`); e.currentTarget.style.setProperty("--my", `${y * 100}%`); }}
                onPointerLeave={(e) => { e.currentTarget.style.transform = ""; }}>
                <span className="lp-priv-icon">{c.icon}</span><h3>{c.title}</h3><p>{c.body}</p>
              </article>
            ))}
          </div>
        </div>
      </div></section>

      <section className="lp-section lp-cta-section"><div className="lp-wrap">
        <div ref={ctaRef} className="lp-rv lp-cta-panel">
          <div className="lp-cta-dots" aria-hidden="true" /><div className="lp-ring lp-cta-ring-a" aria-hidden="true" /><div className="lp-ring lp-cta-ring-b" aria-hidden="true" />
          <span className="lp-float-doc lp-float-doc1" aria-hidden="true">handbook.pdf · p. 14</span>
          <span className="lp-float-doc lp-float-doc2" aria-hidden="true">faithfulness 0.98</span>
          <h2 className="lp-h2 lp-cta-h2">Private by design.<br />Ready for your documents.</h2>
          <p>Upload your first PDF or Markdown collection and inspect verified answers in seconds.</p>
          <button type="button" className="lp-btn lp-btn-white" onClick={onSignIn}>Sign in to workspace <Arrow /></button>
        </div>
      </div></section>

      <footer className="lp-footer"><div className="lp-wrap lp-foot">
        <p>Enterprise RAG · Private by design. Your documents stay on your infrastructure.</p>
        <nav aria-label="Footer">
          <button type="button" onClick={() => scrollTo("retrieval")}>Retrieval</button>
          <button type="button" onClick={() => scrollTo("observability")}>Observability</button>
          <button type="button" onClick={() => scrollTo("privacy")}>Privacy</button>
          <button type="button" onClick={onSignIn}>Sign in</button>
        </nav>
      </div></footer>
    </div>
  );
}
