import "@fontsource-variable/bricolage-grotesque/standard.css"
import "@fontsource-variable/atkinson-hyperlegible-next"
import "./styles/tokens.css"
import "./styles/base.css"
import "./styles/components.css"
import "./styles/screens.css"
import { StrictMode } from "react"
import { createRoot } from "react-dom/client"
import { App } from "./App"

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
  </StrictMode>,
)

if ("serviceWorker" in navigator && import.meta.env.PROD) {
  void navigator.serviceWorker.register("/sw.js", { scope: "/" })
}
