# StarValley · 星谷

A local Flask prototype for posting tasks, submitting work and reviewing it with peers. The interface is in Chinese.

学生和教师可以发布任务、提交作品并互评。首次启动会创建一个空的 SQLite 数据库和上传目录。请使用虚构账号和示例文件体验。

## Run locally

Use Python 3.11 or later. From the repository root on macOS or Linux, run

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
PORT=5050 ALLOWED_EMAIL_DOMAINS=example.org python app.py
```

Open [localhost:5050](http://127.0.0.1:5050/). Register a fictional address such as `reader@example.org`. Use a fresh test password.

## Local data

- The app creates `database.sqlite3` and `uploads/` at startup. Keep these files and logs on your own machine.
- Sessions reset on restart unless you supply a strong `FLASK_SECRET_KEY` through the environment. Keep the value outside Git.
- This is a local demo. Domain filtering alone does not verify account ownership. Avoid using student records, personal files or real credentials.

To check a clean install without a listening server, run `python -m unittest discover -s tests -v`.
