import { useEffect } from "react";
import { Link, useParams } from "react-router-dom";
import { Public } from "../App";
import { useCaseBySlug } from "../landing/useCases";
import { useTitle } from "../title";
import { CloseForm, HowItWorks, LandingFooter, LandingNav, PageBackdrop, TryIt, useReveal } from "./Landing";
import NotFound from "./NotFound";
import "../landing/landing.css";

/** /for/<audience>: the landing page's parts, told for one audience (data in landing/useCases.ts). */
export default function UseCase() {
  const { slug = "" } = useParams();
  const u = useCaseBySlug(slug);
  useTitle(u ? `${u.short}: ${u.title}` : "Not found");
  useReveal();
  useEffect(() => {
    if (!u) return;
    const meta = document.querySelector('meta[name="description"]');
    const before = meta?.getAttribute("content") ?? "";
    meta?.setAttribute("content", u.description);
    return () => { meta?.setAttribute("content", before); };
  }, [u]);
  if (!u) return <Public><NotFound /></Public>;
  return (
    <div className="public lp">
      <PageBackdrop />
      <LandingNav />
      <main>
        <section className="lp-uc-hero" aria-labelledby="uc-h">
          <div className="lp-uc-copy">
            <h1 id="uc-h">{u.title}</h1>
            <p className="lp-uc-lead">{u.lead}</p>
            <div className="lp-actions">
              <Link className="lp-btn primary" to="/signup">Start free</Link>
              <a className="lp-btn" href="#try">Try a prompt</a>
            </div>
            <p className="lp-note">5 free AI edits. No card needed.</p>
          </div>
          <figure className="lp-uc-media">
            <video src={`/landing/edit-${u.video}.mp4`} poster={`/landing/edit-${u.video}.jpg`} muted playsInline loop autoPlay preload="metadata" />
            <figcaption>A real SEKT edit</figcaption>
          </figure>
        </section>

        <section className="lp-does" aria-labelledby="uc-points">
          <h2 id="uc-points" data-reveal>Made for {u.short.toLowerCase()}.</h2>
          <dl className="lp-does-list" data-reveal>
            {u.points.map(([t, d]) => <div key={t}><dt>{t}</dt><dd>{d}</dd></div>)}
          </dl>
        </section>

        <TryIt key={u.slug} initial={u.prompt} />
        <HowItWorks />
        <CloseForm />
      </main>
      <LandingFooter />
    </div>
  );
}
