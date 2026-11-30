from __future__ import annotations

import io
import hmac
import secrets
import uuid
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

import jwt
from fastapi import FastAPI, Depends, HTTPException, Request, Response, UploadFile, File
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, EmailStr, Field
from pydantic_settings import BaseSettings, SettingsConfigDict
from pwdlib import PasswordHash
from sqlalchemy import (
    Boolean, DateTime, ForeignKey, Integer, String, UniqueConstraint,
    create_engine, select, or_, func, desc
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker, Session
from PIL import Image, UnidentifiedImageError


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")
    secret_key: str = "development-only-change-me"
    database_url: str = "sqlite:///./app/data/glass_social.db"
    upload_dir: str = "app/data/uploads"
    secure_cookies: bool = False
    access_token_minutes: int = 10080


settings = Settings()
if settings.secret_key == "development-only-change-me":
    import warnings
    warnings.warn("Set SECRET_KEY to a long random value before production.", RuntimeWarning)

Path("app/data").mkdir(parents=True, exist_ok=True)
Path(settings.upload_dir).mkdir(parents=True, exist_ok=True)
engine = create_engine(
    settings.database_url,
    connect_args={"check_same_thread": False} if settings.database_url.startswith("sqlite") else {},
    pool_pre_ping=True,
)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
hasher = PasswordHash.recommended()


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    username: Mapped[str] = mapped_column(String(24), unique=True, index=True)
    email: Mapped[str] = mapped_column(String(254), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    display_name: Mapped[str] = mapped_column(String(48))
    bio: Mapped[str] = mapped_column(String(280), default="")
    avatar: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    cover: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    is_private: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class Follow(Base):
    __tablename__ = "follows"
    __table_args__ = (UniqueConstraint("follower_id", "following_id"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    follower_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    following_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)


class FollowRequest(Base):
    __tablename__ = "follow_requests"
    __table_args__ = (UniqueConstraint("requester_id", "target_id"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    requester_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    target_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class Post(Base):
    __tablename__ = "posts"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    body: Mapped[str] = mapped_column(String(2000))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, index=True)


class PostLike(Base):
    __tablename__ = "post_likes"
    __table_args__ = (UniqueConstraint("post_id", "user_id"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    post_id: Mapped[int] = mapped_column(ForeignKey("posts.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)


class Comment(Base):
    __tablename__ = "comments"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    post_id: Mapped[int] = mapped_column(ForeignKey("posts.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    body: Mapped[str] = mapped_column(String(1000))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class Conversation(Base):
    __tablename__ = "conversations"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)


class ConversationMember(Base):
    __tablename__ = "conversation_members"
    __table_args__ = (UniqueConstraint("conversation_id", "user_id"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    conversation_id: Mapped[int] = mapped_column(ForeignKey("conversations.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)


class Message(Base):
    __tablename__ = "messages"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    conversation_id: Mapped[int] = mapped_column(ForeignKey("conversations.id", ondelete="CASCADE"), index=True)
    sender_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    body: Mapped[str] = mapped_column(String(4000))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class Notification(Base):
    __tablename__ = "notifications"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    text: Mapped[str] = mapped_column(String(300))
    is_read: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class Report(Base):
    __tablename__ = "reports"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    reporter_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    post_id: Mapped[Optional[int]] = mapped_column(ForeignKey("posts.id", ondelete="CASCADE"), nullable=True)
    reported_user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=True)
    reason: Mapped[str] = mapped_column(String(500))
    status: Mapped[str] = mapped_column(String(20), default="open")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


Base.metadata.create_all(engine)
app = FastAPI(title="Glass Social", version="0.2.0")
app.mount("/static", StaticFiles(directory="app/static"), name="static")
app.mount("/uploads", StaticFiles(directory=settings.upload_dir), name="uploads")

# Lightweight per-process guard. Use a shared Redis limiter when running multiple workers.
_rate: dict[str, deque] = defaultdict(deque)


def rate_limit(request: Request, bucket: str, limit: int, seconds: int = 60):
    key = f"{bucket}:{request.client.host if request.client else 'unknown'}"
    now = datetime.now(timezone.utc).timestamp()
    q = _rate[key]
    while q and q[0] < now - seconds:
        q.popleft()
    if len(q) >= limit:
        raise HTTPException(429, "Слишком много запросов. Попробуйте позже.")
    q.append(now)


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def csrf(request: Request):
    cookie = request.cookies.get("glass_csrf", "")
    header = request.headers.get("x-csrf-token", "")
    if not cookie or not header or not hmac.compare_digest(cookie, header):
        raise HTTPException(403, "CSRF token missing or invalid")


def token(uid: int):
    now = datetime.now(timezone.utc)
    return jwt.encode(
        {"sub": str(uid), "iat": now, "exp": now + timedelta(minutes=settings.access_token_minutes)},
        settings.secret_key,
        algorithm="HS256",
    )


def current(request: Request, db: Session = Depends(get_db)):
    raw = request.cookies.get("glass_access")
    if not raw:
        raise HTTPException(401, "Authentication required")
    try:
        uid = int(jwt.decode(raw, settings.secret_key, algorithms=["HS256"])["sub"])
    except Exception:
        raise HTTPException(401, "Invalid or expired session")
    user = db.get(User, uid)
    if not user:
        raise HTTPException(401, "User not found")
    return user


def optional_user(request: Request, db: Session):
    raw = request.cookies.get("glass_access")
    if not raw:
        return None
    try:
        return db.get(User, int(jwt.decode(raw, settings.secret_key, algorithms=["HS256"])["sub"]))
    except Exception:
        return None


def is_following(db: Session, viewer_id: Optional[int], target_id: int) -> bool:
    if not viewer_id:
        return False
    return bool(db.scalar(select(Follow.id).where(
        Follow.follower_id == viewer_id, Follow.following_id == target_id
    )))


def can_view_user(db: Session, owner: User, viewer: Optional[User]) -> bool:
    return not owner.is_private or (viewer is not None and (
        viewer.id == owner.id or is_following(db, viewer.id, owner.id)
    ))


def ensure_post_visible(db: Session, post: Post, viewer: Optional[User]):
    owner = db.get(User, post.user_id)
    if not owner or not can_view_user(db, owner, viewer):
        raise HTTPException(404, "Публикация не найдена")


def profile(db: Session, user: User, viewer: Optional[User] = None):
    followers = db.scalar(select(func.count()).select_from(Follow).where(Follow.following_id == user.id)) or 0
    following = db.scalar(select(func.count()).select_from(Follow).where(Follow.follower_id == user.id)) or 0
    posts = db.scalar(select(func.count()).select_from(Post).where(Post.user_id == user.id)) or 0
    followed = is_following(db, viewer.id if viewer else None, user.id)
    requested = bool(viewer and db.scalar(select(FollowRequest.id).where(
        FollowRequest.requester_id == viewer.id, FollowRequest.target_id == user.id
    )))
    visible = can_view_user(db, user, viewer)
    return {
        "id": user.id, "username": user.username, "display_name": user.display_name,
        "bio": user.bio, "avatar": user.avatar, "cover": user.cover,
        "is_private": user.is_private, "followers": followers, "following": following,
        "posts": posts if visible else 0, "is_following": followed,
        "follow_requested": requested, "content_visible": visible,
    }


def notify(db: Session, user_id: int, text: str):
    db.add(Notification(user_id=user_id, text=text[:300]))


def post_json(db: Session, post: Post, viewer: Optional[User]):
    author = db.get(User, post.user_id)
    likes = db.scalar(select(func.count()).select_from(PostLike).where(PostLike.post_id == post.id)) or 0
    comments = db.scalar(select(func.count()).select_from(Comment).where(Comment.post_id == post.id)) or 0
    liked = bool(viewer and db.scalar(select(PostLike.id).where(
        PostLike.post_id == post.id, PostLike.user_id == viewer.id
    )))
    return {
        "id": post.id, "body": post.body, "created_at": post.created_at.isoformat(),
        "likes": likes, "comments": comments, "liked": liked,
        "author": {"username": author.username, "display_name": author.display_name, "avatar": author.avatar},
    }


class Register(BaseModel):
    username: str = Field(min_length=3, max_length=24, pattern=r"^[a-zA-Z0-9_]+$")
    email: EmailStr
    password: str = Field(min_length=10, max_length=128)
    display_name: str = Field(min_length=1, max_length=48)


class Login(BaseModel):
    login: str = Field(min_length=1, max_length=254)
    password: str = Field(min_length=1, max_length=128)


class ProfileEdit(BaseModel):
    display_name: Optional[str] = Field(default=None, min_length=1, max_length=48)
    bio: Optional[str] = Field(default=None, max_length=280)
    is_private: Optional[bool] = None


class PostData(BaseModel):
    body: str = Field(min_length=1, max_length=2000)


class MessageData(BaseModel):
    body: str = Field(min_length=1, max_length=4000)


class CommentData(BaseModel):
    body: str = Field(min_length=1, max_length=1000)


class ReportData(BaseModel):
    reason: str = Field(min_length=3, max_length=500)


@app.get("/")
def index():
    return FileResponse("app/static/index.html")


@app.get("/api/health")
def health():
    return {"status": "ok", "service": "glass-social", "version": "0.2.0"}


@app.get("/api/auth/csrf")
def get_csrf(response: Response):
    value = secrets.token_urlsafe(32)
    response.set_cookie(
        "glass_csrf", value, httponly=False, secure=settings.secure_cookies,
        samesite="lax", max_age=86400,
    )
    return {"csrf_token": value}


@app.post("/api/auth/register")
def register(data: Register, request: Request, response: Response, db: Session = Depends(get_db)):
    csrf(request)
    rate_limit(request, "register", 5, 3600)
    name, email = data.username.lower(), str(data.email).lower()
    if db.scalar(select(User.id).where(or_(User.username == name, User.email == email))):
        raise HTTPException(409, "Username or email already used")
    user = User(
        username=name, email=email, password_hash=hasher.hash(data.password),
        display_name=data.display_name.strip(),
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    response.set_cookie(
        "glass_access", token(user.id), httponly=True, secure=settings.secure_cookies,
        samesite="lax", max_age=settings.access_token_minutes * 60,
    )
    return profile(db, user, user)


@app.post("/api/auth/login")
def login(data: Login, request: Request, response: Response, db: Session = Depends(get_db)):
    csrf(request)
    rate_limit(request, "login", 10, 300)
    key = data.login.lower()
    user = db.scalar(select(User).where(or_(User.username == key, User.email == key)))
    if not user or not hasher.verify(data.password, user.password_hash):
        raise HTTPException(401, "Incorrect login or password")
    response.set_cookie(
        "glass_access", token(user.id), httponly=True, secure=settings.secure_cookies,
        samesite="lax", max_age=settings.access_token_minutes * 60,
    )
    return profile(db, user, user)


@app.post("/api/auth/logout")
def logout(request: Request, response: Response):
    csrf(request)
    response.delete_cookie("glass_access", samesite="lax")
    return {"ok": True}


@app.get("/api/auth/me")
def me(user: User = Depends(current), db: Session = Depends(get_db)):
    return profile(db, user, user)


@app.get("/api/users/{username}")
def get_profile(username: str, request: Request, db: Session = Depends(get_db)):
    user = db.scalar(select(User).where(User.username == username.lower()))
    if not user:
        raise HTTPException(404, "User not found")
    viewer = optional_user(request, db)
    return profile(db, user, viewer)


@app.patch("/api/users/me")
def edit_profile(data: ProfileEdit, request: Request, user: User = Depends(current), db: Session = Depends(get_db)):
    csrf(request)
    for key, value in data.model_dump(exclude_unset=True).items():
        setattr(user, key, value.strip() if isinstance(value, str) else value)
    db.commit()
    return profile(db, user, user)


@app.post("/api/users/me/{kind}")
async def upload_image(
    kind: str, request: Request, file: UploadFile = File(...),
    user: User = Depends(current), db: Session = Depends(get_db),
):
    csrf(request)
    rate_limit(request, "upload", 12, 3600)
    if kind not in {"avatar", "cover"}:
        raise HTTPException(404, "Unknown image type")
    raw = await file.read(5 * 1024 * 1024 + 1)
    if len(raw) > 5 * 1024 * 1024:
        raise HTTPException(413, "Image exceeds 5 MB")
    try:
        image = Image.open(io.BytesIO(raw))
        image.verify()
        image = Image.open(io.BytesIO(raw))
        if image.format not in {"JPEG", "PNG", "WEBP"}:
            raise HTTPException(415, "Use JPEG, PNG or WebP")
        image.thumbnail((1600, 1600))
        output = io.BytesIO()
        image.convert("RGB").save(output, format="WEBP", quality=86)
    except (UnidentifiedImageError, OSError):
        raise HTTPException(415, "Invalid image")
    filename = uuid.uuid4().hex + ".webp"
    Path(settings.upload_dir, filename).write_bytes(output.getvalue())
    setattr(user, kind, "/uploads/" + filename)
    db.commit()
    return {"url": getattr(user, kind)}


@app.post("/api/users/{username}/follow")
def follow(username: str, request: Request, user: User = Depends(current), db: Session = Depends(get_db)):
    csrf(request)
    target = db.scalar(select(User).where(User.username == username.lower()))
    if not target:
        raise HTTPException(404, "User not found")
    if target.id == user.id:
        raise HTTPException(400, "Cannot follow yourself")
    existing = db.scalar(select(Follow).where(Follow.follower_id == user.id, Follow.following_id == target.id))
    if existing:
        db.delete(existing)
        action = "unfollowed"
    elif target.is_private:
        pending = db.scalar(select(FollowRequest).where(
            FollowRequest.requester_id == user.id, FollowRequest.target_id == target.id
        ))
        if pending:
            db.delete(pending)
            action = "request_cancelled"
        else:
            db.add(FollowRequest(requester_id=user.id, target_id=target.id))
            notify(db, target.id, "@" + user.username + " запросил подписку")
            action = "requested"
    else:
        db.add(Follow(follower_id=user.id, following_id=target.id))
        notify(db, target.id, "@" + user.username + " подписался на вас")
        action = "followed"
    db.commit()
    return {"action": action, "profile": profile(db, target, user)}


@app.get("/api/follow-requests")
def follow_requests(user: User = Depends(current), db: Session = Depends(get_db)):
    rows = db.scalars(select(FollowRequest).where(FollowRequest.target_id == user.id).order_by(desc(FollowRequest.created_at))).all()
    return [{
        "id": row.id,
        "user": profile(db, db.get(User, row.requester_id), user),
        "created_at": row.created_at.isoformat(),
    } for row in rows]


@app.post("/api/follow-requests/{request_id}/{decision}")
def decide_follow_request(
    request_id: int, decision: str, request: Request,
    user: User = Depends(current), db: Session = Depends(get_db),
):
    csrf(request)
    if decision not in {"accept", "reject"}:
        raise HTTPException(400, "Decision must be accept or reject")
    row = db.get(FollowRequest, request_id)
    if not row or row.target_id != user.id:
        raise HTTPException(404, "Request not found")
    if decision == "accept":
        db.add(Follow(follower_id=row.requester_id, following_id=user.id))
        notify(db, row.requester_id, "Ваша заявка на подписку принята")
    db.delete(row)
    db.commit()
    return {"ok": True, "decision": decision}


@app.get("/api/users")
def search_users(q: str = "", request: Request = None, db: Session = Depends(get_db)):
    term = "%" + q[:40] + "%"
    viewer = optional_user(request, db) if request else None
    users = db.scalars(select(User).where(
        or_(User.username.ilike(term), User.display_name.ilike(term))
    ).limit(30)).all()
    return [{
        "username": user.username, "display_name": user.display_name,
        "bio": user.bio, "avatar": user.avatar, "is_private": user.is_private,
    } for user in users]


@app.get("/api/feed")
def feed(request: Request, db: Session = Depends(get_db)):
    viewer = optional_user(request, db)
    rows = db.execute(select(Post, User).join(User, User.id == Post.user_id).order_by(desc(Post.created_at)).limit(100)).all()
    visible = [
        post_json(db, post, viewer) for post, author in rows
        if can_view_user(db, author, viewer)
    ]
    return visible[:50]


@app.post("/api/posts")
def create_post(data: PostData, request: Request, user: User = Depends(current), db: Session = Depends(get_db)):
    csrf(request)
    rate_limit(request, "post", 20, 3600)
    body = data.body.strip()
    if not body:
        raise HTTPException(422, "Публикация не может быть пустой")
    post = Post(user_id=user.id, body=body)
    db.add(post)
    db.commit()
    db.refresh(post)
    return post_json(db, post, user)


@app.delete("/api/posts/{post_id}")
def delete_post(post_id: int, request: Request, user: User = Depends(current), db: Session = Depends(get_db)):
    csrf(request)
    post = db.get(Post, post_id)
    if not post:
        raise HTTPException(404, "Публикация не найдена")
    if post.user_id != user.id:
        raise HTTPException(403, "Можно удалять только свои публикации")
    db.delete(post)
    db.commit()
    return {"ok": True}


@app.post("/api/posts/{post_id}/like")
def toggle_like(post_id: int, request: Request, user: User = Depends(current), db: Session = Depends(get_db)):
    csrf(request)
    post = db.get(Post, post_id)
    if not post:
        raise HTTPException(404, "Публикация не найдена")
    ensure_post_visible(db, post, user)
    existing = db.scalar(select(PostLike).where(PostLike.post_id == post_id, PostLike.user_id == user.id))
    if existing:
        db.delete(existing)
        liked = False
    else:
        db.add(PostLike(post_id=post_id, user_id=user.id))
        if post.user_id != user.id:
            notify(db, post.user_id, "@" + user.username + " оценил вашу публикацию")
        liked = True
    db.commit()
    count = db.scalar(select(func.count()).select_from(PostLike).where(PostLike.post_id == post_id)) or 0
    return {"liked": liked, "likes": count}


@app.get("/api/posts/{post_id}/comments")
def get_comments(post_id: int, request: Request, db: Session = Depends(get_db)):
    post = db.get(Post, post_id)
    if not post:
        raise HTTPException(404, "Публикация не найдена")
    viewer = optional_user(request, db)
    ensure_post_visible(db, post, viewer)
    rows = db.execute(select(Comment, User).join(User, User.id == Comment.user_id)
                      .where(Comment.post_id == post_id).order_by(Comment.created_at.asc()).limit(100)).all()
    return [{
        "id": comment.id, "body": comment.body, "created_at": comment.created_at.isoformat(),
        "author": {"username": author.username, "display_name": author.display_name, "avatar": author.avatar},
    } for comment, author in rows]


@app.post("/api/posts/{post_id}/comments")
def add_comment(
    post_id: int, data: CommentData, request: Request,
    user: User = Depends(current), db: Session = Depends(get_db),
):
    csrf(request)
    rate_limit(request, "comment", 40, 3600)
    post = db.get(Post, post_id)
    if not post:
        raise HTTPException(404, "Публикация не найдена")
    ensure_post_visible(db, post, user)
    body = data.body.strip()
    if not body:
        raise HTTPException(422, "Комментарий не может быть пустым")
    comment = Comment(post_id=post_id, user_id=user.id, body=body)
    db.add(comment)
    if post.user_id != user.id:
        notify(db, post.user_id, "@" + user.username + " прокомментировал вашу публикацию")
    db.commit()
    db.refresh(comment)
    return {"id": comment.id, "body": comment.body, "created_at": comment.created_at.isoformat()}


@app.post("/api/reports/posts/{post_id}")
def report_post(
    post_id: int, data: ReportData, request: Request,
    user: User = Depends(current), db: Session = Depends(get_db),
):
    csrf(request)
    if not db.get(Post, post_id):
        raise HTTPException(404, "Публикация не найдена")
    db.add(Report(reporter_id=user.id, post_id=post_id, reason=data.reason.strip()))
    db.commit()
    return {"ok": True}


@app.post("/api/reports/users/{username}")
def report_user(
    username: str, data: ReportData, request: Request,
    user: User = Depends(current), db: Session = Depends(get_db),
):
    csrf(request)
    target = db.scalar(select(User).where(User.username == username.lower()))
    if not target or target.id == user.id:
        raise HTTPException(404, "Пользователь не найден")
    db.add(Report(reporter_id=user.id, reported_user_id=target.id, reason=data.reason.strip()))
    db.commit()
    return {"ok": True}


@app.get("/api/notifications")
def notifications(user: User = Depends(current), db: Session = Depends(get_db)):
    rows = db.scalars(select(Notification).where(Notification.user_id == user.id)
                      .order_by(desc(Notification.created_at)).limit(50)).all()
    return [{
        "id": item.id, "text": item.text, "is_read": item.is_read,
        "created_at": item.created_at.isoformat(),
    } for item in rows]


@app.post("/api/notifications/read")
def mark_notifications_read(request: Request, user: User = Depends(current), db: Session = Depends(get_db)):
    csrf(request)
    db.query(Notification).filter(Notification.user_id == user.id, Notification.is_read.is_(False)).update(
        {"is_read": True}, synchronize_session=False
    )
    db.commit()
    return {"ok": True}


@app.post("/api/conversations/{username}")
def start_chat(username: str, request: Request, user: User = Depends(current), db: Session = Depends(get_db)):
    csrf(request)
    other = db.scalar(select(User).where(User.username == username.lower()))
    if not other or other.id == user.id:
        raise HTTPException(404, "User not found")
    if not can_view_user(db, other, user):
        raise HTTPException(403, "Закрытый профиль: сначала подпишитесь")
    ids = {user.id, other.id}
    conversations = db.scalars(select(Conversation).join(ConversationMember)
                               .where(ConversationMember.user_id == user.id)).all()
    for conversation in conversations:
        members = set(db.scalars(select(ConversationMember.user_id).where(
            ConversationMember.conversation_id == conversation.id
        )))
        if members == ids:
            return {"conversation_id": conversation.id}
    conversation = Conversation()
    db.add(conversation)
    db.flush()
    db.add_all([
        ConversationMember(conversation_id=conversation.id, user_id=user.id),
        ConversationMember(conversation_id=conversation.id, user_id=other.id),
    ])
    db.commit()
    return {"conversation_id": conversation.id}


@app.get("/api/conversations")
def chats(user: User = Depends(current), db: Session = Depends(get_db)):
    result = []
    memberships = db.scalars(select(ConversationMember).where(ConversationMember.user_id == user.id)).all()
    for membership in memberships:
        other = db.scalar(select(User).join(ConversationMember, ConversationMember.user_id == User.id)
                          .where(ConversationMember.conversation_id == membership.conversation_id, User.id != user.id))
        last = db.scalar(select(Message).where(Message.conversation_id == membership.conversation_id)
                         .order_by(desc(Message.created_at)).limit(1))
        if other:
            result.append({
                "id": membership.conversation_id,
                "user": {"username": other.username, "display_name": other.display_name, "avatar": other.avatar},
                "last_message": last.body if last else "",
            })
    return result


def ensure_member(db: Session, conversation_id: int, user_id: int):
    if not db.scalar(select(ConversationMember.id).where(
        ConversationMember.conversation_id == conversation_id,
        ConversationMember.user_id == user_id,
    )):
        raise HTTPException(404, "Conversation not found")


@app.get("/api/conversations/{cid}/messages")
def get_messages(cid: int, user: User = Depends(current), db: Session = Depends(get_db)):
    ensure_member(db, cid, user.id)
    messages = db.scalars(select(Message).where(Message.conversation_id == cid)
                          .order_by(Message.created_at.asc()).limit(200)).all()
    return [{
        "id": message.id, "body": message.body, "sender_id": message.sender_id,
        "created_at": message.created_at.isoformat(),
    } for message in messages]


@app.post("/api/conversations/{cid}/messages")
def send_message(
    cid: int, data: MessageData, request: Request,
    user: User = Depends(current), db: Session = Depends(get_db),
):
    csrf(request)
    rate_limit(request, "message", 90, 60)
    ensure_member(db, cid, user.id)
    body = data.body.strip()
    if not body:
        raise HTTPException(422, "Сообщение не может быть пустым")
    message = Message(conversation_id=cid, sender_id=user.id, body=body)
    db.add(message)
    db.commit()
    db.refresh(message)
    return {"id": message.id, "body": message.body, "created_at": message.created_at.isoformat()}
