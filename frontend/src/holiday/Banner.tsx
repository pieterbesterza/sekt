// The dashboard's advent strip: today's door with one action, or the countdown before 1 December.
import { Link } from "react-router-dom";
import { Icon } from "../components/Icon";
import { todaysDoor, useHoliday } from "./advent";

export function AdventBanner() {
  const { season, cal } = useHoliday();
  if (!season || !cal || cal.phase === "off") return null;
  const today = todaysDoor(cal);
  const next = cal.phase === "open" && cal.day < 25 ? cal.day + 1 : null;
  const [num, title, line, cta] = cal.phase === "before"
    ? [String(cal.days_to_go), `The advent calendar opens in ${cal.days_to_go === 1 ? "one day" : `${cal.days_to_go} days`}`, "25 doors of festive video ideas, editing tips and free AI edits, one a day.", "Have a look"]
    : today
      ? [String(today.day), `Door ${today.day} is ready to open`, today.day === 24 ? `Your Christmas Eve gift is ${cal.eve_credits} free AI edits.` : "There might be free AI edits behind it. They only last for the day.", "Open today's door"]
      : cal.phase === "after"
        ? ["25", "Thanks for opening the calendar with us", "Every door is open now. Catch up on the video ideas you missed.", "See the calendar"]
        : [String(cal.day), "You opened today's door", next ? `Door ${next} opens tomorrow. ${cal.opened} of 25 open so far.` : "Merry Christmas from SEKT.", "See the calendar"];
  return (
    <Link to="/advent" className={`adv-banner ${today ? "ready" : ""}`}>
      <span className="adv-banner-door tc" aria-hidden="true">{num}</span>
      <span className="grow">
        <b>{title}</b>
        <span className="small muted">{line}</span>
      </span>
      <span className="btn sm adv-banner-cta">{today ? <Icon name="gift" size={14} /> : null}{cta}</span>
    </Link>
  );
}
