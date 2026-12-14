# Knock

A web app that helps overlooked builders get noticed by startups.

## Quickstart

### 1. Create and activate a virtual environment

```bash
python3 -m venv venv
source venv/bin/activate
```

### 2. Install dependencies

```bash
pip install -r backend/requirements.txt
```

### 3. Configure environment variables

```bash
cp .env.example .env
```

Set `GEMINI_API_KEY`, `GEMINI_MODEL`, `VERIFIER_MODEL`, `SCORER_MODEL`, and `GITHUB_TOKEN` in `.env`.

Generate a cookie signing secret in your terminal (never paste secrets into chat or commit `.env`):

```bash
python -c "import secrets; print(secrets.token_hex(32))"
```

Set `SESSION_SECRET` to that value and `BASE_URL=http://localhost:8000` in `.env`.

### 4. GitHub OAuth app setup (required for production login)

1. Open GitHub → **Settings** → **Developer settings** → **OAuth Apps** → **New OAuth App**.
2. Set **Homepage URL** to `http://localhost:8000`.
3. Set **Authorization callback URL** to `http://localhost:8000/auth/github/callback`.
4. Copy the generated Client ID and Client Secret into `.env` as `GITHUB_CLIENT_ID` and `GITHUB_CLIENT_SECRET`.

### 5. Run the development server

Start the backend API server from the project root:

```bash
ENV=development uvicorn backend.app.main:app --reload --port 8000
```

To develop the UI without burning Gemini or GitHub quota (when `ENV=development` only):

```bash
ENV=development OFFLINE_STUBS=1 uvicorn backend.app.main:app --reload --port 8000
```

In a second terminal, install and run the Next.js frontend (which proxies `/api/*` and `/auth/*` to `http://localhost:8000` so cookies remain same-origin on `http://localhost:3000`):

```bash
cd front
npm install
npm run dev
```

Open [http://localhost:3000/login](http://localhost:3000/login) in your browser. If testing live GitHub OAuth through the Next.js proxy, set `BASE_URL=http://localhost:3000` in `.env` and configure `http://localhost:3000/auth/github/callback` as an Authorization callback URL in your GitHub OAuth App.

Or run the end-to-end offline API smoke suite:

```bash
python -u backend/scripts/smoke_api.py --offline
```

### 6. Check health endpoint

Verify the server is running:

```bash
curl http://localhost:8000/health
```

Expected response:

```json
{"status": "ok"}
```

## Production Deployment (Vercel + Render)

- **Frontend (`front/`) on Vercel:** Set **Root Directory** to `front` and add `NEXT_PUBLIC_API_URL` pointing to your Render backend URL.
- **Backend (`backend/`) on Render:** Deploy via [render.yaml](render.yaml) (Free tier) and set `BASE_URL`, `FRONTEND_URL`, `GEMINI_API_KEY`, `GITHUB_TOKEN`, `GITHUB_CLIENT_ID`, and `GITHUB_CLIENT_SECRET`.
- **GitHub OAuth App:** Set **Homepage URL** to your Vercel URL and **Authorization callback URL** to `https://<your-render-url>/auth/github/callback`.
