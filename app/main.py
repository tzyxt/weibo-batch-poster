"""FastAPI entrypoint for the local Weibo autoposter dashboard."""

from __future__ import annotations

import re
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, validator

from .storage import IMAGES_DIR, Store, new_id, now_text
from .weibo import WeiboAutomation


APP_DIR = Path(__file__).resolve().parent
STATIC_DIR = APP_DIR / "static"

app = FastAPI(title="微博自动发帖 Web 版")
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

store = Store()
background_pool = ThreadPoolExecutor(max_workers=4)
account_locks: Dict[str, threading.Lock] = {}
account_locks_guard = threading.Lock()

MAX_IMAGE_BYTES = 10 * 1024 * 1024
MAX_UPLOAD_FILES = 30
MAX_POST_IMAGES = 9
ALLOWED_IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".gif", ".webp"}
CANONICAL_MIME = {
    "jpeg": "image/jpeg",
    "png": "image/png",
    "gif": "image/gif",
    "webp": "image/webp",
}


def clean_text(value: str, max_len: int, field_name: str) -> str:
    value = (value or "").strip()
    if not value:
        raise ValueError(f"{field_name}不能为空")
    if len(value) > max_len:
        raise ValueError(f"{field_name}不能超过 {max_len} 个字符")
    return value


class GroupIn(BaseModel):
    name: str = Field(..., max_length=40)
    color: str = "#1f7a8c"

    @validator("name")
    def validate_name(cls, value: str) -> str:
        return clean_text(value, 40, "分组名称")

    @validator("color")
    def validate_color(cls, value: str) -> str:
        value = (value or "#1f7a8c").strip()
        if not re.fullmatch(r"#[0-9a-fA-F]{6}", value):
            raise ValueError("颜色必须是 #RRGGBB 格式")
        return value


class GroupPatch(BaseModel):
    name: Optional[str] = None
    color: Optional[str] = None


class AccountIn(BaseModel):
    name: str = Field(..., max_length=60)
    note: str = Field("", max_length=200)
    group_ids: List[str] = []

    @validator("name")
    def validate_name(cls, value: str) -> str:
        return clean_text(value, 60, "账号名称")


class AccountPatch(BaseModel):
    name: Optional[str] = None
    note: Optional[str] = None
    group_ids: Optional[List[str]] = None


class TemplateIn(BaseModel):
    name: str = Field(..., max_length=80)
    content: str = Field(..., max_length=2000)

    @validator("name")
    def validate_name(cls, value: str) -> str:
        return clean_text(value, 80, "模板名称")

    @validator("content")
    def validate_content(cls, value: str) -> str:
        return clean_text(value, 2000, "模板内容")


class TemplatePatch(BaseModel):
    name: Optional[str] = None
    content: Optional[str] = None


class LoginIn(BaseModel):
    timeout_sec: int = Field(300, ge=30, le=900)


class PostJobIn(BaseModel):
    template_id: Optional[str] = None
    content: Optional[str] = Field(None, max_length=2000)
    group_ids: List[str] = []
    account_ids: List[str] = []
    image_ids: List[str] = []
    auto_publish: bool = True
    countdown_sec: int = Field(5, ge=0, le=60)
    concurrency: int = Field(2, ge=1, le=6)


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/state")
def api_state() -> Dict[str, Any]:
    return store.state()


@app.post("/api/images")
async def upload_images(files: List[UploadFile] = File(...)) -> List[Dict[str, Any]]:
    if not files:
        raise HTTPException(status_code=400, detail="请选择图片文件")
    if len(files) > MAX_UPLOAD_FILES:
        raise HTTPException(status_code=400, detail=f"一次最多上传 {MAX_UPLOAD_FILES} 张图片")

    uploaded: List[Dict[str, Any]] = []
    for file in files:
        image = await save_upload_image(file)
        uploaded.append(image)
    return uploaded


@app.get("/api/images")
def list_images() -> List[Dict[str, Any]]:
    return store.list_images()


@app.get("/api/images/{image_id}/file")
def get_image_file(image_id: str) -> FileResponse:
    image = store.get_image(image_id)
    if not image:
        raise HTTPException(status_code=404, detail="图片不存在")
    image_path = safe_image_path(image["file_path"])
    return FileResponse(image_path, media_type=image["mime_type"], filename=image["original_name"])


@app.delete("/api/images/{image_id}")
def delete_image(image_id: str) -> Dict[str, bool]:
    return {"ok": store.delete_image(image_id)}


@app.post("/api/groups")
def create_group(payload: GroupIn) -> Dict[str, Any]:
    try:
        return store.create_group(payload.name, payload.color)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.patch("/api/groups/{group_id}")
def update_group(group_id: str, payload: GroupPatch) -> Dict[str, Any]:
    name = payload.name.strip() if payload.name is not None else None
    color = payload.color.strip() if payload.color is not None else None
    if color is not None and not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
        raise HTTPException(status_code=422, detail="颜色必须是 #RRGGBB 格式")
    group = store.update_group(group_id, name, color)
    if not group:
        raise HTTPException(status_code=404, detail="分组不存在")
    return group


@app.delete("/api/groups/{group_id}")
def delete_group(group_id: str) -> Dict[str, bool]:
    return {"ok": store.delete_group(group_id)}


@app.post("/api/accounts")
def create_account(payload: AccountIn) -> Dict[str, Any]:
    ensure_groups_exist(payload.group_ids)
    return store.create_account(payload.name, payload.note.strip(), payload.group_ids)


@app.patch("/api/accounts/{account_id}")
def update_account(account_id: str, payload: AccountPatch) -> Dict[str, Any]:
    if payload.group_ids is not None:
        ensure_groups_exist(payload.group_ids)
    account = store.update_account(
        account_id,
        name=payload.name.strip() if payload.name is not None else None,
        note=payload.note.strip() if payload.note is not None else None,
        group_ids=payload.group_ids,
    )
    if not account:
        raise HTTPException(status_code=404, detail="账号不存在")
    return account


@app.delete("/api/accounts/{account_id}")
def delete_account(account_id: str) -> Dict[str, bool]:
    return {"ok": store.delete_account(account_id)}


@app.post("/api/accounts/{account_id}/login")
def login_account(account_id: str, payload: LoginIn) -> Dict[str, Any]:
    account = store.get_account(account_id)
    if not account:
        raise HTTPException(status_code=404, detail="账号不存在")
    job = store.create_job("login", f"登录账号：{account['name']}", {"account_id": account_id})
    background_pool.submit(run_login_job, job["id"], account_id, payload.timeout_sec)
    return {"job_id": job["id"]}


@app.post("/api/templates")
def create_template(payload: TemplateIn) -> Dict[str, Any]:
    return store.create_template(payload.name, payload.content)


@app.patch("/api/templates/{template_id}")
def update_template(template_id: str, payload: TemplatePatch) -> Dict[str, Any]:
    template = store.update_template(
        template_id,
        name=payload.name.strip() if payload.name is not None else None,
        content=payload.content.strip() if payload.content is not None else None,
    )
    if not template:
        raise HTTPException(status_code=404, detail="模板不存在")
    return template


@app.delete("/api/templates/{template_id}")
def delete_template(template_id: str) -> Dict[str, bool]:
    return {"ok": store.delete_template(template_id)}


@app.post("/api/post-jobs")
def create_post_job(payload: PostJobIn) -> Dict[str, Any]:
    images = resolve_images(payload.image_ids)
    content = resolve_content(payload, allow_empty=bool(images))
    targets = resolve_targets(payload.group_ids, payload.account_ids)
    if not targets:
        raise HTTPException(status_code=400, detail="请选择至少一个目标账号或分组")
    title = f"批量发帖：{len(targets)} 个账号"
    image_paths = [safe_image_path(image["file_path"]) for image in images]
    job = store.create_job(
        "post",
        title,
        {
            "account_ids": [item["id"] for item in targets],
            "group_ids": payload.group_ids,
            "image_ids": [image["id"] for image in images],
            "image_count": len(images),
            "auto_publish": payload.auto_publish,
            "countdown_sec": payload.countdown_sec,
            "concurrency": payload.concurrency,
        },
    )
    background_pool.submit(run_post_job, job["id"], targets, content, image_paths, payload)
    return {"job_id": job["id"], "account_count": len(targets), "image_count": len(images)}


@app.get("/api/jobs")
def list_jobs() -> List[Dict[str, Any]]:
    return store.list_jobs(limit=50)


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str) -> Dict[str, Any]:
    job = store.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="任务不存在")
    return job


def ensure_groups_exist(group_ids: List[str]) -> None:
    groups = {item["id"] for item in store.list_groups()}
    missing = [group_id for group_id in group_ids if group_id not in groups]
    if missing:
        raise HTTPException(status_code=400, detail=f"分组不存在：{', '.join(missing)}")


async def save_upload_image(file: UploadFile) -> Dict[str, Any]:
    original_name = Path(file.filename or "image").name
    ext = Path(original_name).suffix.lower()
    if ext not in ALLOWED_IMAGE_EXTS:
        raise HTTPException(status_code=400, detail=f"{original_name} 不是支持的图片格式")

    data = await file.read(MAX_IMAGE_BYTES + 1)
    if len(data) > MAX_IMAGE_BYTES:
        raise HTTPException(status_code=400, detail=f"{original_name} 超过 10MB")
    if not data:
        raise HTTPException(status_code=400, detail=f"{original_name} 是空文件")

    detected = detect_image_type(data)
    if not detected:
        raise HTTPException(status_code=400, detail=f"{original_name} 不是有效图片")
    if detected == "jpeg" and ext not in {".jpg", ".jpeg"}:
        raise HTTPException(status_code=400, detail=f"{original_name} 扩展名与图片内容不一致")
    if detected != "jpeg" and ext != f".{detected}":
        raise HTTPException(status_code=400, detail=f"{original_name} 扩展名与图片内容不一致")

    image_id = new_id()
    stored_name = f"{image_id}{ext}"
    image_path = IMAGES_DIR / stored_name
    image_path.write_bytes(data)
    return store.create_image(
        original_name=original_name,
        stored_name=stored_name,
        file_path=image_path,
        mime_type=CANONICAL_MIME[detected],
        size_bytes=len(data),
    )


def detect_image_type(data: bytes) -> Optional[str]:
    if data.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "gif"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def safe_image_path(file_path: str) -> Path:
    image_path = Path(file_path).resolve()
    image_root = IMAGES_DIR.resolve()
    if image_root not in image_path.parents or not image_path.exists():
        raise HTTPException(status_code=404, detail="图片文件不存在")
    return image_path


def resolve_images(image_ids: List[str]) -> List[Dict[str, Any]]:
    ids = list(dict.fromkeys(image_ids))
    if len(ids) > MAX_POST_IMAGES:
        raise HTTPException(status_code=400, detail=f"单条微博最多选择 {MAX_POST_IMAGES} 张图片")
    images = store.get_images(ids)
    missing = [image_id for image_id in ids if image_id not in {image["id"] for image in images}]
    if missing:
        raise HTTPException(status_code=404, detail=f"图片不存在：{', '.join(missing)}")
    return images


def resolve_content(payload: PostJobIn, allow_empty: bool = False) -> str:
    if payload.template_id:
        template = store.get_template(payload.template_id)
        if not template:
            raise HTTPException(status_code=404, detail="模板不存在")
        content = template["content"]
    else:
        content = payload.content or ""
    content = content.strip()
    if not content and not allow_empty:
        raise HTTPException(status_code=400, detail="发帖内容不能为空")
    return content


def resolve_targets(group_ids: List[str], account_ids: List[str]) -> List[Dict[str, Any]]:
    accounts = store.list_accounts()
    selected: Dict[str, Dict[str, Any]] = {}
    group_set = set(group_ids)
    account_set = set(account_ids)
    for account in accounts:
        if account["id"] in account_set or group_set.intersection(account["group_ids"]):
            selected[account["id"]] = account
    return list(selected.values())


def render_template(content: str, account: Dict[str, Any], group_names: List[str]) -> str:
    now = datetime.now()
    values = {
        "account": account["name"],
        "groups": "、".join(group_names),
        "date": now.strftime("%Y-%m-%d"),
        "time": now.strftime("%H:%M"),
        "datetime": now.strftime("%Y-%m-%d %H:%M"),
    }
    rendered = content
    for key, value in values.items():
        rendered = rendered.replace("{{" + key + "}}", value)
    return rendered


def run_login_job(job_id: str, account_id: str, timeout_sec: int) -> None:
    store.start_job(job_id)
    account = store.get_account(account_id)
    if not account:
        store.finish_job(job_id, "failed", "账号不存在")
        return
    store.add_job_log(job_id, "info", "启动登录浏览器。", account_id)
    try:
        with account_lock(account_id):
            automation = WeiboAutomation(
                Path(account["profile_dir"]),
                logger=lambda message: store.add_job_log(job_id, "info", message, account_id),
            )
            automation.login(timeout_sec=timeout_sec)
        store.update_account(account_id, status="ready", last_login_at=now_text())
        store.finish_job(job_id, "completed", "登录完成")
    except Exception as exc:
        store.update_account(account_id, status="login_failed")
        store.add_job_log(job_id, "error", str(exc), account_id)
        store.finish_job(job_id, "failed", str(exc))


def run_post_job(
    job_id: str,
    targets: List[Dict[str, Any]],
    content: str,
    image_paths: List[Path],
    payload: PostJobIn,
) -> None:
    store.start_job(job_id)
    groups = {item["id"]: item["name"] for item in store.list_groups()}
    successes: Set[str] = set()
    failures: Dict[str, str] = {}
    store.add_job_log(
        job_id,
        "info",
        f"准备向 {len(targets)} 个账号发送普通微博，图片 {len(image_paths)} 张。",
    )

    def post_one(account: Dict[str, Any]) -> str:
        group_names = [groups[group_id] for group_id in account["group_ids"] if group_id in groups]
        rendered = render_template(content, account, group_names)
        store.add_job_log(job_id, "info", f"开始发帖：{account['name']}", account["id"])
        with account_lock(account["id"]):
            automation = WeiboAutomation(
                Path(account["profile_dir"]),
                logger=lambda message: store.add_job_log(job_id, "info", message, account["id"]),
            )
            result = automation.post(
                rendered,
                image_paths=image_paths,
                auto_publish=payload.auto_publish,
                countdown_sec=payload.countdown_sec,
            )
        store.update_account(account["id"], status="ready", last_post_at=now_text())
        store.add_job_log(job_id, "info", f"账号 {account['name']} 处理完成：{result}", account["id"])
        return account["id"]

    max_workers = min(payload.concurrency, len(targets))
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        future_map = {pool.submit(post_one, account): account for account in targets}
        for future in as_completed(future_map):
            account = future_map[future]
            try:
                successes.add(future.result())
            except Exception as exc:
                message = str(exc)
                failures[account["id"]] = message
                store.update_account(account["id"], status="post_failed")
                store.add_job_log(job_id, "error", f"{account['name']} 发帖失败：{message}", account["id"])

    if failures and successes:
        status = "partial"
    elif failures:
        status = "failed"
    else:
        status = "completed"
    summary = f"成功 {len(successes)} 个，失败 {len(failures)} 个。"
    store.add_job_log(job_id, "info", summary)
    store.finish_job(job_id, status, summary)


def account_lock(account_id: str) -> threading.Lock:
    with account_locks_guard:
        if account_id not in account_locks:
            account_locks[account_id] = threading.Lock()
        return account_locks[account_id]
