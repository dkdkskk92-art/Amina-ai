# Glass Social

A standalone social platform with a Liquid Glass interface.

## Stack
- FastAPI
- SQLAlchemy 2
- SQLite for local development; PostgreSQL in production
- Cookie-based JWT authentication with CSRF protection
- Responsive vanilla HTML/CSS/JavaScript frontend

## Run

```bash
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\\Scripts\\activate
pip install -r requirements.txt
cp .env.example .env
uvicorn app.main:app --reload
```

Open http://127.0.0.1:8000. API docs: http://127.0.0.1:8000/docs.

Set a long random `SECRET_KEY` and `DATABASE_URL` before deployment. Persistent uploads are stored under `app/data/uploads` by default; mount that directory on persistent storage in production.

## Current scope
Authentication, profiles, follows, posts, conversations, and messages are implemented as the initial application foundation. Production deployment still requires configuring a database, persistent storage, HTTPS, rate limiting, email verification, and operational monitoring.
