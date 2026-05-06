# 微博自动发帖 Web 版

本项目参考 `happydog-intj/weibo-autoposter` 的 Playwright 普通微博发帖流程，扩展为本地 Web 管理台。

## 功能

- 多微博账号管理
- 账号分组，例如漫画组、电视剧组
- 发帖模板管理
- 图片上传与图片库管理
- 按分组或账号批量发送普通微博
- 每个账号使用独立 Playwright 浏览器 profile 保存登录态
- 本地 SQLite 存储配置、任务和日志

## 启动

```powershell
pip install -r requirements.txt
python -m playwright install chromium
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

打开：

```text
http://127.0.0.1:8000
```

## 使用流程

1. 在「分组」里创建漫画组、电视剧组等。
2. 在「账号」里添加账号名称，并勾选所属分组。
3. 点击账号的「登录」按钮，浏览器会打开微博登录页，扫码或账号密码登录。
4. 在「模板」里保存发帖模板。
5. 在「图片」里上传配图素材。
6. 在「发帖」里选择模板、目标分组/账号和配图，点击「开始发帖」。

## 模板变量

发帖内容支持简单变量替换：

- `{{account}}`：账号名称
- `{{groups}}`：账号所属分组
- `{{date}}`：本地日期
- `{{time}}`：本地时间
- `{{datetime}}`：本地日期时间

## 图片

- 支持 `jpg/jpeg/png/gif/webp`
- 单张图片限制 10MB
- 单条微博最多选择 9 张图片
- 图片会先保存到本地 `data/uploads/images/`，再在发帖时交给微博页面上传

## 安全说明

- 不保存微博密码。
- 微博登录态保存在本机 `data/profiles/<账号ID>/` 中。
- `data/` 已加入 `.gitignore`，不要把它上传到代码仓库。
- 本工具仅建议在本机 `127.0.0.1` 使用。
