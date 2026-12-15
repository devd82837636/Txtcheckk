<p align="center">
  <img src="https://img.shields.io/badge/TXT--TO--VIDEO--BOT-red?style=for-the-badge&logo=telegram"/>
</p>

<h1 align="center">
  <img src="https://readme-typing-svg.demolab.com?font=Fira+Code&weight=900&size=32&pause=1000&center=true&vCenter=true&multiline=true&repeat=true&width=435&lines=TXT+TO+VIDEO+BOT;Convert+Text+into+Styled+Video;Deploy+it+in+1+Click!"/>
</h1>

---

### **Features**
- Convert your txt into video 
- Working fine for pw, appx and classplus txt
- Multiple modes & custom output options
- Supports `/upload`, `/advance`, `/spidy`, and more

---

### **Bot Commands**
```
/start       - Run bot / welcome
/help        - Show all commands
/status      - Bot uptime and active tasks
/stop        - Cancel your current task
/cancel      - Alias for /stop
/update      - Admin-only update announcement
/upload      - TXT upload workflow (also /king)
/advance     - Advance download
/spidy       - All types txt
/alpha       - Alpha mode
/bravo       - Bravo mode
```

---

### 🚀 Deploy to Render (Free Web Service)

This repository uses the Dockerfile to run the Telegram bot and HTTP health server in the same web-service process. The HTTP server binds to Render's `PORT` environment variable and responds at `/` and `/health`.

1. Push this repository to your GitHub account.
2. In Render, select **New → Web Service** and connect the repository.
3. Select **Docker** as the runtime (Render will use the included `Dockerfile`).
4. Choose the **Free** instance type. Do not create a Background Worker.
5. Add these environment variables under the service's Environment settings:
   - `API_ID` — Telegram API ID (integer)
   - `API_HASH` — Telegram API hash
   - `BOT_TOKEN` — Telegram bot token from BotFather
   - `ADMIN_IDS` — optional comma-separated Telegram numeric user IDs; required for private auto-deploy notices and `/update`
   - `UPDATE_CHAT_ID` — optional numeric group/channel/chat ID for deployment announcements (bot must be able to post there)
   - `DEPLOY_VERSION` — optional deployment version; Render's `RENDER_GIT_COMMIT` is used automatically when available
6. Leave the Docker start command empty so the Dockerfile's `CMD` runs `python main.py`.
7. Create the service and wait for the image build and deploy to finish.
8. Open `https://YOUR-SERVICE.onrender.com/health`; a healthy service returns `{"status":"ok","service":"txt-to-video-bot"}`.
9. To receive automatic deploy notifications, add your numeric Telegram user ID to `ADMIN_IDS` (start the bot in private once first). Example: `ADMIN_IDS=123456789`. Optionally set `UPDATE_CHAT_ID` to a numeric group/channel ID where the bot can post. The bot sends one notice per deployment version; `/update` lets an admin send the notice manually. `DEPLOY_VERSION` is optional; Render's `RENDER_GIT_COMMIT` is used automatically when available.
10. On every startup, the bot synchronizes its Telegram command menu. The admin-only `/update` command announces the current deployed version; it does not download or install code by itself. Pushing code to the connected Git repository triggers the Render deployment.

Render supplies `PORT` automatically. Do not set a fixed port. The free web service may spin down when idle; its first request after an idle period can take time to wake it.

**Note:** The bundled `youtube_cookies.txt` is a safe empty template because the original archive contained private session cookies. Add fresh cookies only if your YouTube download workflow requires authenticated access.

---

### 🖥️ Run on VPS
```bash
# Update system and install dependencies
sudo apt update && sudo apt install git python3-pip -y

# Clone the repo
git clone https://github.com/popeye68/TXT-TO-VIDEO
cd TXT-TO-VIDEO

# Install requirements
pip3 install -r requirements.txt

# Export environment variables or add them in config.py
export API_ID=123456
export API_HASH=your_api_hash
export BOT_TOKEN=your_bot_token

# Run the bot
python3 main.py
```
---

### 📸 Screenshots
<p align="center">
  <img src="img/screenshot1.jpg" width="400"/>
  <img src="img/screenshot2.jpg" width="400"/>
</p>

---

### ⚡ Feel Free to Fork and Customize
This project is open source — you're welcome to change or enhance it after forking.

---

### Connect with us
<p align="center">
  <a href="https://t.me/spidy_bots">
    <img src="https://img.shields.io/badge/Telegram-%40spidy__bots-blue?style=for-the-badge&logo=telegram"/>
  </a>
</p>

<p align="center">
  <img src="https://img.shields.io/github/stars/popeye68/TXT-TO-VIDEO?style=social">
  <img src="https://img.shields.io/github/forks/popeye68/TXT-TO-VIDEO?style=social">
</p>


## Final stability fixes
- TXT handlers now reject non-TXT uploads and ignore blank/malformed lines.
- The selected starting link number is reused consistently (no second invalid integer parse).
- The active downloader uses an asyncio subprocess, supports cancellation, checks its exit code, and verifies the output file exists.
- Per-link and workflow failures are logged with tracebacks.
- Configure `ADMIN_IDS` and optionally `UPDATE_CHAT_ID` for deployment announcements. Configure `DEPLOY_VERSION` when your host does not provide `RENDER_GIT_COMMIT`.
- `/update` sends an announcement; code deployment itself is performed by GitHub/Render auto-deploy.
