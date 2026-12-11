// /advent: SEKT Advent. 25 doors in a shuffled order like a paper calendar, today's lit in candle gold. Opening a
// door swings it open on its hinge and shows the gift in the panel above the calendar (no popup: the calendar stays
// in view). Video ideas start a project with the prompt waiting in the composer.
import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api } from "../api";
import { useApp } from "../App";
import { celebrate } from "../celebrate";
import { Icon } from "../components/Icon";
import { putDraft } from "../start";
import { type Calendar, type Door, type Gift, openDoor, useAdvent } from "./advent";

// the order the doors hang in; 24 and 25 are the big ones
const ORDER = [7, 15, 2, 21, 11, 24, 4, 18, 9, 1, 13, 23, 6, 19, 3, 16, 25, 10, 22, 5, 12, 8, 20, 14, 17];
const ICON: Record<Gift["kind"], string> = { credits: "gift", idea: "film", tip: "bulb", eve: "star", christmas: "gift" };
const EVE_MAX = 8; // EVE_BASE + EVE_MAX in backend/app/advent.py
const MONTH = "December";

export default function AdventPage() {
  const cal = useAdvent();
  const { reloadMe, toast } = useApp();
  const [shown, setShown] = useState<number | null>(null);
  const [swinging, setSwinging] = useState<number | null>(null);
  const [busy, setBusy] = useState<number | null>(null);

  useEffect(() => { document.title = "Advent · SEKT"; }, []);
  // land on today's gift if it's already open, else the newest open door
  useEffect(() => {
    if (!cal || shown !== null) return;
    const open = cal.doors.filter((d) => d.state === "opened");
    const today = open.find((d) => d.day === cal.day);
    if (today || open.length) setShown((today ?? open.sort((a, b) => b.day - a.day)[0]).day);
  }, [cal]); // eslint-disable-line react-hooks/exhaustive-deps

  const open = async (d: Door) => {
    if (d.state === "opened") { setShown(d.day); return; }
    if (d.state === "locked") {
      toast(cal?.phase === "before" ? `No peeking! The first door opens on 1 ${MONTH}.` : `No peeking! Door ${d.day} opens on ${d.day} ${MONTH}.`);
      return;
    }
    setBusy(d.day);
    try {
      const r = await openDoor(d.day);
      setSwinging(d.day);
      setTimeout(() => setSwinging(null), 900);
      setShown(d.day);
      const n = r.door.gift?.credits_given ?? 0;
      if (r.first && n) {
        celebrate(["#e5534b", "#f2c46d", "#4f9d78", "#88c5ec", "#ffffff"]);
        reloadMe();
      }
    } catch (e: any) {
      toast(e.message, "error");
    } finally {
      setBusy(null);
    }
  };

  if (!cal) return <div className="advent"><div className="topbar"><h1>SEKT Advent</h1></div><div className="adv-grid skeleton-grid" aria-hidden="true">{ORDER.map((n) => <div key={n} className={`door skeleton ${span(n)}`} />)}</div></div>;
  if (!cal.theme) return (
    <div className="advent">
      <div className="topbar"><h1>SEKT Advent</h1></div>
      <div className="glass pad muted">The advent calendar is packed away until next Christmas. <Link to="/" className="link">Back to your projects</Link></div>
    </div>
  );

  const byDay = new Map(cal.doors.map((d) => [d.day, d]));
  const door = shown ? byDay.get(shown) : undefined;
  return (
    <div className="advent">
      <div className="topbar">
        <div className="grow">
          <h1>SEKT Advent</h1>
          <div className="muted" style={{ marginTop: 2 }}>One door a day until Christmas: festive video ideas, editing tips and free AI edits.</div>
        </div>
        <span className="chip tc">{cal.opened} of 25 open</span>
      </div>

      <div className="adv-top">
        {door?.gift ? <GiftPanel door={door} /> : <Intro cal={cal} />}
        <EveMeter cal={cal} />
      </div>

      <div className="adv-grid" role="list" aria-label={`Advent calendar, ${cal.opened} of 25 doors open`}>
        {ORDER.map((n) => {
          const d = byDay.get(n)!;
          return <DoorTile key={n} d={d} on={shown === n} swinging={swinging === n} busy={busy === n} onOpen={() => open(d)} />;
        })}
      </div>
      <p className="small faint adv-rules">
        Credit gifts are free AI edits you can use on any project; they count as free credits, so they run on Sonnet.
        A door opened after its day still shows its idea, but its credits are only there on the day.
      </p>
    </div>
  );
}

const span = (n: number) => (n === 24 ? "big" : n === 25 || n === 1 ? "wide" : "");

function DoorTile({ d, on, swinging, busy, onOpen }: { d: Door; on: boolean; swinging: boolean; busy: boolean; onOpen: () => void }) {
  const label = d.state === "opened" ? `Door ${d.day}, open: ${d.gift?.title}` : d.state === "today" ? `Door ${d.day}, open today's door`
    : d.state === "late" ? `Door ${d.day}, missed, open it late` : `Door ${d.day}, opens on ${d.day} ${MONTH}`;
  return (
    <div role="listitem" className={`door ${span(d.day)} ${d.state} ${on ? "on" : ""}`}>
      <button className="door-btn" onClick={onOpen} aria-label={label} aria-pressed={d.state === "opened" ? on : undefined} disabled={busy}>
        {d.state === "opened" && d.gift ? (
          <span className="door-in">
            <span className="door-num tc">{d.day}</span>
            <Icon name={ICON[d.gift.kind]} size={d.day === 24 ? 30 : 20} />
            <span className="door-title">{d.gift.title}</span>
          </span>
        ) : (
          <span className="door-face">
            <span className="door-num">{d.day}</span>
            {d.state === "today" && <span className="door-tag">{busy ? <span className="spinner" style={{ width: 11, height: 11 }} /> : "Open me"}</span>}
            {d.state === "late" && <span className="door-tag quiet">Open late</span>}
            {d.state === "locked" && <span className="door-lock"><Icon name="lock" size={13} /></span>}
            {d.state === "today" && <span className="door-star"><Icon name="star" size={14} /></span>}
          </span>
        )}
      </button>
      {swinging && <span className="door-leaf" aria-hidden="true"><span className="door-num">{d.day}</span></span>}
    </div>
  );
}

function Intro({ cal }: { cal: Calendar }) {
  const today = cal.doors.find((d) => d.state === "today");
  return (
    <section className="adv-panel">
      <div className="adv-big tc">{cal.phase === "before" ? cal.days_to_go : today ? today.day : "25"}</div>
      <div className="grow">
        <h2>{cal.phase === "before" ? `${cal.days_to_go === 1 ? "One day" : `${cal.days_to_go} days`} until the first door`
          : today ? `Door ${today.day} is waiting` : cal.phase === "after" ? "That's a wrap for this year" : "See you tomorrow"}</h2>
        <p className="muted">{cal.phase === "before" ? "The calendar opens on 1 December. Come back every day: some doors hide free AI edits, and they only last for the day."
          : today ? "Open it on the calendar below. Some doors hide free AI edits, others a video idea you can start in one click."
            : cal.phase === "after" ? "Thanks for opening the calendar with us. Every door is open now, so catch up on any ideas you missed."
              : "Today's door is open. Tomorrow's opens at midnight, your time."}</p>
      </div>
    </section>
  );
}

function GiftPanel({ door }: { door: Door }) {
  const g = door.gift!;
  const nav = useNavigate();
  const { toast } = useApp();
  const [starting, setStarting] = useState(false);
  const start = async () => {
    if (!g.prompt) return;
    setStarting(true);
    try {
      const p = await api<{ id: string }>("/api/projects", { body: { name: g.title, style: null } });
      putDraft(p.id, g.prompt);
      nav(`/p/${p.id}`);
    } catch (e: any) {
      toast(e.message, "error");
      setStarting(false);
    }
  };
  const copy = async () => {
    try { await navigator.clipboard.writeText(g.prompt ?? ""); toast("Prompt copied", "ok"); } catch { toast("Select the prompt and copy it", "error"); }
  };
  const given = g.credits_given ?? 0;
  const note = g.note === "late" ? "Opened after its day, so its credits had melted. Tomorrow's door keeps its gift if you open it on the day."
    : g.note === "not_eligible" ? "Credit gifts aren't available on this account, but the ideas and tips are all yours."
      : g.note === "sold_out" ? "Today's credit gifts all went before you got here. Try tomorrow's door early." : null;
  return (
    <section className="adv-panel gift" aria-live="polite">
      <div className="adv-big tc">{door.day}</div>
      <div className="grow col" style={{ gap: 8 }}>
        <div>
          <h2>{g.title}</h2>
          <p className="muted">{g.body}</p>
        </div>
        {given > 0 && <div className="adv-won"><Icon name="gift" size={15} /> {given} free AI {given === 1 ? "edit" : "edits"} added to your credits</div>}
        {note && <div className="small faint">{note}</div>}
        {g.prompt && (
          <>
            <blockquote className="adv-prompt">{g.prompt}</blockquote>
            <div className="row wrap">
              <button className="btn primary sm" disabled={starting} onClick={start}>{starting ? <span className="spinner" style={{ width: 12, height: 12 }} /> : <Icon name="plus" size={14} />} Start this video</button>
              <button className="btn sm ghost" onClick={copy}><Icon name="copy" size={14} /> Copy prompt</button>
            </div>
          </>
        )}
      </div>
    </section>
  );
}

function EveMeter({ cal }: { cal: Calendar }) {
  const eve = cal.doors.find((d) => d.day === 24);
  const done = eve?.state === "opened";
  const n = done ? eve?.gift?.credits_given ?? 0 : cal.eve_credits;
  return (
    <section className="adv-eve">
      <div className="row"><Icon name="star" size={15} /><b className="grow">Christmas Eve gift</b><span className="tc">{n} {n === 1 ? "edit" : "edits"}</span></div>
      <div className="progress" style={{ marginTop: 8 }}><i style={{ width: `${Math.min(100, (n / EVE_MAX) * 100)}%` }} /></div>
      <div className="tiny faint" style={{ marginTop: 8 }}>
        {!cal.eligible ? "Credit gifts aren't available on this account."
          : done ? "Opened. Merry Christmas!" : "It starts at 3 and grows by one for every 4 doors you open on their day, up to 8."}
      </div>
      <div className="tiny faint" style={{ marginTop: 4 }}>{cal.on_time} {cal.on_time === 1 ? "door" : "doors"} opened on the day · {cal.credits_won} free edits won so far</div>
    </section>
  );
}
