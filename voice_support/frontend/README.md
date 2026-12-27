# The app's page

The page the app serves on its ingress port (`voice/ui/server.py`), in two
pages: Settings, the wake word sensitivity, and Debug, debug mode for wake
word verification, where the wake words a satellite sends are kept, listened
to, tagged and downloaded. Each is at its own path (`/settings`, `/debug`,
`src/util/route.ts`). Built with the ESPHome Device
Builder's stack and look — Lit, Home Assistant's Web Awesome, rspack,
TypeScript — and much of its plumbing (see NOTICE).

```bash
corepack pnpm install
corepack pnpm build      # dist/, which the app serves
corepack pnpm dev        # http://localhost:5173, /ws and /api proxied to the app on 8099
corepack pnpm lint       # tsc
corepack pnpm test       # vitest
```

The app and the page ship together, in one image: there is no version
between them to negotiate. Strings live in `src/translations/en.json`.
