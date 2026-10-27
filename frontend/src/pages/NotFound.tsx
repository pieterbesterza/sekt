import { Link } from "react-router-dom";
import { useTitle } from "../title";

export default function NotFound() {
  useTitle("Page not found");
  return (
    <div className="glass legal" style={{ textAlign: "center" }}>
      <div className="big-code gradient-text">404</div>
      <h1>This page cut itself out</h1>
      <p className="muted">The link may be old, or the project was deleted.</p>
      <Link className="btn primary" to="/">Go home</Link>
    </div>
  );
}
