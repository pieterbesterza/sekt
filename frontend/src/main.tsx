import React from "react";
import ReactDOM from "react-dom/client";
import { BrowserRouter } from "react-router-dom";
import App from "./App";
import "./styles.css";
import { captureReferral } from "./referral";
import Intro from "./components/Intro";
import { isApp } from "./native";

captureReferral(); // before routing, so a redirect can't drop the ?ref= code

// the app opens with its intro once per launch (the website never shows it); the app loads underneath meanwhile
function Root() {
  const [intro, setIntro] = React.useState(isApp);
  const done = React.useCallback(() => setIntro(false), []);
  return (
    <>
      <BrowserRouter>
        <App />
      </BrowserRouter>
      {intro && <Intro onDone={done} />}
    </>
  );
}

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <Root />
  </React.StrictMode>,
);
