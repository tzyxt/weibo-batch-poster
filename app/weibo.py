"""Playwright automation for normal Weibo posts."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Callable, Iterable, List, Optional

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import TimeoutError as PlaywrightTimeout
from playwright.sync_api import sync_playwright


LOGIN_SIGNALS = [
    'textarea[placeholder*="有什么新鲜事"]',
    'textarea[placeholder*="分享新鲜事"]',
    '[contenteditable="true"][placeholder*="有什么新鲜事"]',
    ".gn_name",
    'a[href*="/u/"]',
]

COMPOSE_SELECTORS = [
    'textarea[placeholder*="有什么新鲜事"]',
    'textarea[placeholder*="分享新鲜事"]',
    '[contenteditable="true"][placeholder*="有什么新鲜事"]',
    '[contenteditable="true"][aria-label*="有什么新鲜事"]',
    'div[contenteditable="true"]',
]

PUBLISH_SELECTORS = [
    'button:has-text("发送")',
    'div[role="button"]:has-text("发送")',
    '.woo-button-main:has-text("发送")',
    '[node-type="submit"]',
]

IMAGE_TRIGGER_SELECTORS = [
    'button:has-text("图片")',
    'div[role="button"]:has-text("图片")',
    'a:has-text("图片")',
    '[title*="图片"]',
    '[aria-label*="图片"]',
    '[class*="pic"]',
    '[class*="image"]',
]


class WeiboAutomation:
    def __init__(self, profile_dir: Path, logger: Optional[Callable[[str], None]] = None) -> None:
        self.profile_dir = profile_dir
        self.logger = logger or (lambda message: None)

    def login(self, timeout_sec: int = 300) -> None:
        self.profile_dir.mkdir(parents=True, exist_ok=True)
        self._log("打开微博登录页，请在弹出的浏览器里完成扫码或账号密码登录。")
        with sync_playwright() as p:
            context = p.chromium.launch_persistent_context(
                user_data_dir=str(self.profile_dir),
                headless=False,
                slow_mo=60,
                viewport={"width": 1280, "height": 900},
            )
            try:
                page = self._first_page(context)
                page.goto("https://passport.weibo.com/sso/signin", wait_until="domcontentloaded")
                self._wait_for_login(page, timeout_sec=timeout_sec)
                self._log("已检测到登录成功，登录态已保存。")
            finally:
                context.close()

    def post(
        self,
        content: str,
        image_paths: Optional[List[Path]] = None,
        auto_publish: bool = True,
        countdown_sec: int = 5,
        manual_hold_sec: int = 180,
    ) -> str:
        image_paths = image_paths or []
        if not content.strip() and not image_paths:
            raise ValueError("发帖内容和图片不能同时为空。")
        self.profile_dir.mkdir(parents=True, exist_ok=True)
        with sync_playwright() as p:
            context = p.chromium.launch_persistent_context(
                user_data_dir=str(self.profile_dir),
                headless=False,
                slow_mo=50,
                viewport={"width": 1280, "height": 900},
            )
            try:
                page = self._first_page(context)
                self._log("打开微博首页。")
                page.goto("https://weibo.com/", wait_until="domcontentloaded", timeout=60_000)
                try:
                    self._wait_for_login(page, timeout_sec=25)
                except TimeoutError as exc:
                    raise RuntimeError("账号登录态失效，请先重新登录该账号。") from exc

                if content.strip():
                    self._fill_compose(page, content)
                else:
                    self._focus_compose(page)
                if image_paths:
                    self._upload_images(page, image_paths)
                if not auto_publish:
                    self._log(f"内容已填入，保留浏览器 {manual_hold_sec} 秒供手动点击发送。")
                    page.wait_for_timeout(manual_hold_sec * 1000)
                    return "filled"

                for seconds_left in range(max(countdown_sec, 0), 0, -1):
                    self._log(f"{seconds_left} 秒后自动点击发送。")
                    page.wait_for_timeout(1000)
                self._click_publish(page)
                page.wait_for_timeout(3000)
                self._log(f"发送流程完成，当前页面：{page.url}")
                return "published"
            finally:
                context.close()

    def _wait_for_login(self, page, timeout_sec: int) -> None:
        deadline = time.time() + timeout_sec
        last_error = ""
        while time.time() < deadline:
            for selector in LOGIN_SIGNALS:
                try:
                    locator = page.locator(selector).first
                    if locator.count() and locator.is_visible(timeout=500):
                        self._log(f"检测到登录信号：{selector}")
                        return
                except (PlaywrightTimeout, PlaywrightError) as exc:
                    last_error = str(exc)
            page.wait_for_timeout(1000)
        raise TimeoutError(f"超过 {timeout_sec} 秒仍未检测到微博登录。{last_error}")

    def _fill_compose(self, page, content: str) -> None:
        compose = self._focus_compose(page)
        compose.click(timeout=5_000)
        page.keyboard.press("Control+A")
        page.keyboard.press("Backspace")
        try:
            compose.fill(content, timeout=5_000)
        except PlaywrightError:
            compose.click(timeout=5_000)
            page.keyboard.insert_text(content)
        self._log(f"已填入发帖内容（{len(content)} 字）。")

    def _focus_compose(self, page):
        compose = self._first_visible(page, COMPOSE_SELECTORS, timeout_sec=20)
        if compose is None:
            raise RuntimeError("未找到微博首页普通发帖输入框。")
        compose.click(timeout=5_000)
        return compose

    def _upload_images(self, page, image_paths: List[Path]) -> None:
        paths = [str(path.resolve()) for path in image_paths]
        missing = [path for path in image_paths if not path.exists()]
        if missing:
            raise RuntimeError(f"图片文件不存在：{', '.join(str(path) for path in missing)}")

        self._log(f"准备上传图片 {len(paths)} 张。")
        if self._set_existing_file_input(page, paths):
            self._wait_for_image_preview(page, len(paths))
            self._log(f"已上传图片 {len(paths)} 张。")
            return

        for selector in IMAGE_TRIGGER_SELECTORS:
            try:
                trigger = page.locator(selector).first
                if not (trigger.count() and trigger.is_visible(timeout=1000)):
                    continue
                with page.expect_file_chooser(timeout=5_000) as chooser_info:
                    trigger.click(timeout=5_000)
                chooser_info.value.set_files(paths)
                self._wait_for_image_preview(page, len(paths))
                self._log(f"已上传图片 {len(paths)} 张。")
                return
            except (PlaywrightTimeout, PlaywrightError):
                continue

        if self._set_existing_file_input(page, paths, include_hidden=True):
            self._wait_for_image_preview(page, len(paths))
            self._log(f"已上传图片 {len(paths)} 张。")
            return

        raise RuntimeError("未找到微博图片上传入口，请检查页面是否改版。")

    def _set_existing_file_input(
        self,
        page,
        paths: List[str],
        include_hidden: bool = False,
    ) -> bool:
        inputs = page.locator('input[type="file"]')
        try:
            count = inputs.count()
        except PlaywrightError:
            return False
        for index in range(count):
            file_input = inputs.nth(index)
            try:
                if include_hidden or file_input.is_visible(timeout=500):
                    file_input.set_input_files(paths, timeout=8_000)
                    return True
            except (PlaywrightTimeout, PlaywrightError):
                continue
        return False

    def _wait_for_image_preview(self, page, expected_count: int) -> None:
        preview_selectors = [
            'img[src*="sinaimg"]',
            'img[src^="blob:"]',
            '[class*="preview"] img',
            '[class*="pic"] img',
        ]
        deadline = time.time() + 45
        while time.time() < deadline:
            for selector in preview_selectors:
                try:
                    if page.locator(selector).count() >= min(expected_count, 1):
                        page.wait_for_timeout(1000)
                        return
                except PlaywrightError:
                    continue
            page.wait_for_timeout(1000)
        self._log("未检测到图片预览，继续尝试发布；如果微博仍在上传，发送按钮可能会自行等待。")

    def _click_publish(self, page) -> None:
        for selector in PUBLISH_SELECTORS:
            try:
                button = page.locator(selector).first
                if button.count() and button.is_visible(timeout=1500):
                    button.click(timeout=5_000)
                    self._log(f"已点击普通微博“发送”按钮：{selector}")
                    return
            except (PlaywrightTimeout, PlaywrightError):
                continue
        raise RuntimeError("未找到普通微博“发送”按钮，请检查微博页面是否改版或内容是否未成功填入。")

    def _first_visible(self, page, selectors: Iterable[str], timeout_sec: int):
        deadline = time.time() + timeout_sec
        while time.time() < deadline:
            for selector in selectors:
                try:
                    locator = page.locator(selector).first
                    if locator.count() and locator.is_visible(timeout=500):
                        self._log(f"找到发帖输入框：{selector}")
                        return locator
                except (PlaywrightTimeout, PlaywrightError):
                    continue
            page.wait_for_timeout(500)
        return None

    def _first_page(self, context):
        return context.pages[0] if context.pages else context.new_page()

    def _log(self, message: str) -> None:
        self.logger(message)
