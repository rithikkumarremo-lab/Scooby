# SCOOBY (cloud-first foundation)

Backend: Python + Starlette/uvicorn. UI: installable iPhone web app (PWA). No PC or Mac needed.

## Deploy free from your iPhone (Safari)
1. github.com -> sign up -> New repository `scooby` (private) -> upload these files
   (or open the repo and press `.` to use github.dev in the browser).
2. render.com -> sign in with GitHub -> New -> Blueprint -> pick the repo (uses render.yaml).
3. In the Render dashboard open the service -> Environment:
   - copy the generated `SCOOBY_TOKEN` (your password)
   - add `GEMINI_API_KEY` (free key from aistudio.google.com/apikey)
4. Open your `https://….onrender.com` URL in Safari, paste the token,
   then Share -> Add to Home Screen.

## Limits of the free setup
- Render free sleeps after ~15 min idle (first request takes ~1 min) and its disk is wiped
  on restart, so chat history/usage reset. Add a persistent database before relying on memory.
- Notifications only fire while the app is open or recently used (no true push yet).
- Voice input uses Safari speech recognition; it can be unreliable in Home Screen mode.

## Cost control
Free providers are tried first. Paid providers stay blocked until you approve them and set a
daily USD limit in the app. SCOOBY never creates cloud resources by itself.
Prices in providers.py are pessimistic estimates; set <NAME>_PRICE_IN/OUT and <NAME>_MODEL to match your plan.

## Tests
`pip install pytest && python -m pytest`
