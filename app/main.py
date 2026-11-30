from __future__ import annotations
import io, secrets, hmac, uuid
from pathlib import Path
from datetime import datetime, timedelta, timezone
from typing import Optional
import jwt
from fastapi import FastAPI, Depends, HTTPException, Request, Response, UploadFile, File
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, EmailStr, Field
from pydantic_settings import BaseSettings, SettingsConfigDict
from pwdlib import PasswordHash
from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, UniqueConstraint, create_engine, select, or_, func
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker, Session
from PIL import Image, UnidentifiedImageError

class Settings(BaseSettings):
    model_config=SettingsConfigDict(env_file=".env",extra="ignore")
    secret_key:str="development-only-change-me"
    database_url:str="sqlite:///./app/data/glass_social.db"
    upload_dir:str="app/data/uploads"
    secure_cookies:bool=False
    access_token_minutes:int=10080
settings=Settings()
Path("app/data").mkdir(parents=True,exist_ok=True)
Path(settings.upload_dir).mkdir(parents=True,exist_ok=True)
engine=create_engine(settings.database_url,connect_args={"check_same_thread":False} if settings.database_url.startswith("sqlite") else {})
SessionLocal=sessionmaker(bind=engine,autoflush=False,expire_on_commit=False)
hasher=PasswordHash.recommended()
class Base(DeclarativeBase): pass
class User(Base):
    __tablename__="users"
    id:Mapped[int]=mapped_column(Integer,primary_key=True)
    username:Mapped[str]=mapped_column(String(24),unique=True,index=True)
    email:Mapped[str]=mapped_column(String(254),unique=True,index=True)
    password_hash:Mapped[str]=mapped_column(String(255))
    display_name:Mapped[str]=mapped_column(String(48))
    bio:Mapped[str]=mapped_column(String(280),default="")
    avatar:Mapped[Optional[str]]=mapped_column(String(255),nullable=True)
    cover:Mapped[Optional[str]]=mapped_column(String(255),nullable=True)
    is_private:Mapped[bool]=mapped_column(Boolean,default=False)
    created_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow)
class Follow(Base):
    __tablename__="follows"
    __table_args__=(UniqueConstraint("follower_id","following_id"),)
    id:Mapped[int]=mapped_column(Integer,primary_key=True)
    follower_id:Mapped[int]=mapped_column(ForeignKey("users.id",ondelete="CASCADE"),index=True)
    following_id:Mapped[int]=mapped_column(ForeignKey("users.id",ondelete="CASCADE"),index=True)
class Post(Base):
    __tablename__="posts"
    id:Mapped[int]=mapped_column(Integer,primary_key=True)
    user_id:Mapped[int]=mapped_column(ForeignKey("users.id",ondelete="CASCADE"),index=True)
    body:Mapped[str]=mapped_column(String(2000))
    created_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow)
class Conversation(Base):
    __tablename__="conversations"
    id:Mapped[int]=mapped_column(Integer,primary_key=True)
class ConversationMember(Base):
    __tablename__="conversation_members"
    __table_args__=(UniqueConstraint("conversation_id","user_id"),)
    id:Mapped[int]=mapped_column(Integer,primary_key=True)
    conversation_id:Mapped[int]=mapped_column(ForeignKey("conversations.id",ondelete="CASCADE"),index=True)
    user_id:Mapped[int]=mapped_column(ForeignKey("users.id",ondelete="CASCADE"),index=True)
class Message(Base):
    __tablename__="messages"
    id:Mapped[int]=mapped_column(Integer,primary_key=True)
    conversation_id:Mapped[int]=mapped_column(ForeignKey("conversations.id",ondelete="CASCADE"),index=True)
    sender_id:Mapped[int]=mapped_column(ForeignKey("users.id",ondelete="CASCADE"))
    body:Mapped[str]=mapped_column(String(4000))
    created_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow)
class Notification(Base):
    __tablename__="notifications"
    id:Mapped[int]=mapped_column(Integer,primary_key=True)
    user_id:Mapped[int]=mapped_column(ForeignKey("users.id",ondelete="CASCADE"),index=True)
    text:Mapped[str]=mapped_column(String(300))
    is_read:Mapped[bool]=mapped_column(Boolean,default=False)
    created_at:Mapped[datetime]=mapped_column(DateTime,default=datetime.utcnow)
Base.metadata.create_all(engine)
app=FastAPI(title="Glass Social",version="0.1.0")
app.mount("/static",StaticFiles(directory="app/static"),name="static")
app.mount("/uploads",StaticFiles(directory=settings.upload_dir),name="uploads")
def get_db():
    db=SessionLocal()
    try: yield db
    finally: db.close()
def csrf(request:Request):
    c=request.cookies.get("glass_csrf",""); h=request.headers.get("x-csrf-token","")
    if not c or not h or not hmac.compare_digest(c,h): raise HTTPException(403,"CSRF token missing or invalid")
def token(uid:int):
    now=datetime.now(timezone.utc)
    return jwt.encode({"sub":str(uid),"iat":now,"exp":now+timedelta(minutes=settings.access_token_minutes)},settings.secret_key,algorithm="HS256")
def current(request:Request,db:Session=Depends(get_db)):
    raw=request.cookies.get("glass_access")
    if not raw: raise HTTPException(401,"Authentication required")
    try: uid=int(jwt.decode(raw,settings.secret_key,algorithms=["HS256"])["sub"])
    except Exception: raise HTTPException(401,"Invalid or expired session")
    user=db.get(User,uid)
    if not user: raise HTTPException(401,"User not found")
    return user
def profile(db:Session,u:User,viewer:Optional[User]=None):
    followers=db.scalar(select(func.count()).select_from(Follow).where(Follow.following_id==u.id)) or 0
    following=db.scalar(select(func.count()).select_from(Follow).where(Follow.follower_id==u.id)) or 0
    posts=db.scalar(select(func.count()).select_from(Post).where(Post.user_id==u.id)) or 0
    is_following=bool(viewer and db.scalar(select(Follow.id).where(Follow.follower_id==viewer.id,Follow.following_id==u.id)))
    return {"id":u.id,"username":u.username,"display_name":u.display_name,"bio":u.bio,"avatar":u.avatar,"cover":u.cover,"is_private":u.is_private,"followers":followers,"following":following,"posts":posts,"is_following":is_following}
class Register(BaseModel):
    username:str=Field(min_length=3,max_length=24,pattern=r"^[a-zA-Z0-9_]+$")
    email:EmailStr
    password:str=Field(min_length=8,max_length=128)
    display_name:str=Field(min_length=1,max_length=48)
class Login(BaseModel):
    login:str
    password:str
class ProfileEdit(BaseModel):
    display_name:Optional[str]=Field(default=None,min_length=1,max_length=48)
    bio:Optional[str]=Field(default=None,max_length=280)
    is_private:Optional[bool]=None
class PostData(BaseModel):
    body:str=Field(min_length=1,max_length=2000)
class MessageData(BaseModel):
    body:str=Field(min_length=1,max_length=4000)
@app.get("/")
def index(): return FileResponse("app/static/index.html")
@app.get("/api/health")
def health(): return {"status":"ok","service":"glass-social"}
@app.get("/api/auth/csrf")
def get_csrf(response:Response):
    value=secrets.token_urlsafe(32)
    response.set_cookie("glass_csrf",value,httponly=False,secure=settings.secure_cookies,samesite="lax",max_age=86400)
    return {"csrf_token":value}
@app.post("/api/auth/register")
def register(data:Register,request:Request,response:Response,db:Session=Depends(get_db)):
    csrf(request); name=data.username.lower(); email=str(data.email).lower()
    if db.scalar(select(User.id).where(or_(User.username==name,User.email==email))): raise HTTPException(409,"Username or email already used")
    u=User(username=name,email=email,password_hash=hasher.hash(data.password),display_name=data.display_name.strip())
    db.add(u); db.commit(); db.refresh(u)
    response.set_cookie("glass_access",token(u.id),httponly=True,secure=settings.secure_cookies,samesite="lax",max_age=settings.access_token_minutes*60)
    return profile(db,u,u)
@app.post("/api/auth/login")
def login(data:Login,request:Request,response:Response,db:Session=Depends(get_db)):
    csrf(request); key=data.login.lower()
    u=db.scalar(select(User).where(or_(User.username==key,User.email==key)))
    if not u or not hasher.verify(data.password,u.password_hash): raise HTTPException(401,"Incorrect login or password")
    response.set_cookie("glass_access",token(u.id),httponly=True,secure=settings.secure_cookies,samesite="lax",max_age=settings.access_token_minutes*60)
    return profile(db,u,u)
@app.post("/api/auth/logout")
def logout(request:Request,response:Response):
    csrf(request); response.delete_cookie("glass_access"); return {"ok":True}
@app.get("/api/auth/me")
def me(u:User=Depends(current),db:Session=Depends(get_db)): return profile(db,u,u)
@app.get("/api/users/{username}")
def get_profile(username:str,request:Request,db:Session=Depends(get_db)):
    u=db.scalar(select(User).where(User.username==username.lower()))
    if not u: raise HTTPException(404,"User not found")
    viewer=None
    raw=request.cookies.get("glass_access")
    if raw:
        try: viewer=db.get(User,int(jwt.decode(raw,settings.secret_key,algorithms=["HS256"])["sub"]))
        except Exception: pass
    return profile(db,u,viewer)
@app.patch("/api/users/me")
def edit_profile(data:ProfileEdit,request:Request,u:User=Depends(current),db:Session=Depends(get_db)):
    csrf(request)
    for k,v in data.model_dump(exclude_unset=True).items(): setattr(u,k,v.strip() if isinstance(v,str) else v)
    db.commit(); return profile(db,u,u)
@app.post("/api/users/me/{kind}")
async def upload_image(kind:str,request:Request,file:UploadFile=File(...),u:User=Depends(current),db:Session=Depends(get_db)):
    csrf(request)
    if kind not in {"avatar","cover"}: raise HTTPException(404,"Unknown image type")
    raw=await file.read(5*1024*1024+1)
    if len(raw)>5*1024*1024: raise HTTPException(413,"Image exceeds 5 MB")
    try:
        im=Image.open(io.BytesIO(raw)); im.verify(); im=Image.open(io.BytesIO(raw))
        if im.format not in {"JPEG","PNG","WEBP"}: raise HTTPException(415,"Use JPEG, PNG or WebP")
        im.thumbnail((1400,1400)); out=io.BytesIO(); im.convert("RGB").save(out,format="WEBP",quality=86)
    except (UnidentifiedImageError,OSError): raise HTTPException(415,"Invalid image")
    name=uuid.uuid4().hex+".webp"; Path(settings.upload_dir,name).write_bytes(out.getvalue())
    setattr(u,kind,"/uploads/"+name); db.commit(); return {"url":getattr(u,kind)}
@app.post("/api/users/{username}/follow")
def follow(username:str,request:Request,u:User=Depends(current),db:Session=Depends(get_db)):
    csrf(request); other=db.scalar(select(User).where(User.username==username.lower()))
    if not other: raise HTTPException(404,"User not found")
    if other.id==u.id: raise HTTPException(400,"Cannot follow yourself")
    row=db.scalar(select(Follow).where(Follow.follower_id==u.id,Follow.following_id==other.id))
    if row: db.delete(row); action="unfollowed"
    else: db.add(Follow(follower_id=u.id,following_id=other.id)); db.add(Notification(user_id=other.id,text="@"+u.username+" подписался на вас")); action="followed"
    db.commit(); return {"action":action,"profile":profile(db,other,u)}
@app.get("/api/users")
def search_users(q:str="",db:Session=Depends(get_db)):
    term="%"+q[:40]+"%"
    return [{"username":u.username,"display_name":u.display_name,"bio":u.bio,"avatar":u.avatar} for u in db.scalars(select(User).where(or_(User.username.ilike(term),User.display_name.ilike(term))).limit(30))]
@app.get("/api/feed")
def feed(db:Session=Depends(get_db)):
    rows=db.execute(select(Post,User).join(User,User.id==Post.user_id).order_by(Post.created_at.desc()).limit(50)).all()
    return [{"id":p.id,"body":p.body,"created_at":p.created_at.isoformat(),"author":{"username":u.username,"display_name":u.display_name,"avatar":u.avatar}} for p,u in rows]
@app.post("/api/posts")
def create_post(data:PostData,request:Request,u:User=Depends(current),db:Session=Depends(get_db)):
    csrf(request); p=Post(user_id=u.id,body=data.body.strip()); db.add(p); db.commit(); db.refresh(p)
    return {"id":p.id,"body":p.body,"created_at":p.created_at.isoformat()}
@app.get("/api/notifications")
def notifications(u:User=Depends(current),db:Session=Depends(get_db)):
    return [{"id":n.id,"text":n.text,"is_read":n.is_read} for n in db.scalars(select(Notification).where(Notification.user_id==u.id).order_by(Notification.created_at.desc()).limit(50))]
@app.post("/api/conversations/{username}")
def start_chat(username:str,request:Request,u:User=Depends(current),db:Session=Depends(get_db)):
    csrf(request); other=db.scalar(select(User).where(User.username==username.lower()))
    if not other or other.id==u.id: raise HTTPException(404,"User not found")
    ids={u.id,other.id}
    for c in db.scalars(select(Conversation).join(ConversationMember).where(ConversationMember.user_id==u.id)):
        members=set(db.scalars(select(ConversationMember.user_id).where(ConversationMember.conversation_id==c.id)))
        if members==ids: return {"conversation_id":c.id}
    c=Conversation(); db.add(c); db.flush()
    db.add_all([ConversationMember(conversation_id=c.id,user_id=u.id),ConversationMember(conversation_id=c.id,user_id=other.id)]); db.commit()
    return {"conversation_id":c.id}
@app.get("/api/conversations")
def chats(u:User=Depends(current),db:Session=Depends(get_db)):
    result=[]
    for m in db.scalars(select(ConversationMember).where(ConversationMember.user_id==u.id)):
        other=db.scalar(select(User).join(ConversationMember,ConversationMember.user_id==User.id).where(ConversationMember.conversation_id==m.conversation_id,User.id!=u.id))
        last=db.scalar(select(Message).where(Message.conversation_id==m.conversation_id).order_by(Message.created_at.desc()).limit(1))
        if other: result.append({"id":m.conversation_id,"user":{"username":other.username,"display_name":other.display_name},"last_message":last.body if last else ""})
    return result
@app.get("/api/conversations/{cid}/messages")
def get_messages(cid:int,u:User=Depends(current),db:Session=Depends(get_db)):
    if not db.scalar(select(ConversationMember.id).where(ConversationMember.conversation_id==cid,ConversationMember.user_id==u.id)): raise HTTPException(404,"Conversation not found")
    return [{"id":m.id,"body":m.body,"sender_id":m.sender_id,"created_at":m.created_at.isoformat()} for m in db.scalars(select(Message).where(Message.conversation_id==cid).order_by(Message.created_at.asc()).limit(200))]
@app.post("/api/conversations/{cid}/messages")
def send_message(cid:int,data:MessageData,request:Request,u:User=Depends(current),db:Session=Depends(get_db)):
    csrf(request)
    if not db.scalar(select(ConversationMember.id).where(ConversationMember.conversation_id==cid,ConversationMember.user_id==u.id)): raise HTTPException(404,"Conversation not found")
    m=Message(conversation_id=cid,sender_id=u.id,body=data.body.strip()); db.add(m); db.commit(); db.refresh(m)
    return {"id":m.id,"body":m.body,"created_at":m.created_at.isoformat()}
