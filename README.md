# Vivid Chat 

**Vivid Chat** is a Python-based Telegram chat bot program, vivid is designed for high-flexibility roleplay and conversation management.  
It works with **local Ollama deployments** and **Ollama-hosted online models**, allowing flexible switching between local and remote inference.

---

## 📋 Prerequisites
For assistance with the prerequisites below, you can refer to YouTube or consult an AI like Google Gemini or ChatGPT.
- **Python 3.10+**: Download and install from [python.org](https://www.python.org/downloads/). To verify your installation, run `python --version` in a Windows Command Prompt or a Linux terminal.
- An **Ollama account**: Sign up at [ollama.com](https://ollama.com).
- A **Telegram account**: You must have Telegram installed on your phone or desktop to interact with the bot.
- **GitHub**: If you want to *git clone* the repository; for the average user (mostly Windows 10/11 users), just ***download the ZIP file***. If you are using a **Raspberry Pi**, you should check if **Git** is installed with `git --version`.

*If you are worried that the zip file contains any malicious code, just drag it up to your favorite online chatbot and ask it.*

---

## 🛠️ Installation
**Tip:** If you encounter errors during installation, ChatGPT and Google Gemini are excellent resources. Simply copy and paste the error message or upload the `system/` package to your preferred AI assistant for quick troubleshooting.

For quick installation guides for Windows or Linux / macOS please go to the [Vivid Chat App](https://www.youtube.com/@VividChatApp) YouTube channel.

### 🎥 OS-Specific Installation Guides
- [▶️ Windows Installation Guide](https://www.youtube.com/@VividChatApp)
- [▶️ Linux / macOS Installation Guide](https://www.youtube.com/@VividChatApp)

### 1. Verify Python Installation
Before setting up the bot, ensure you have **Python 3.10 or higher** installed. 

#### **How to check:**
*   **Windows**: Open Command Prompt or PowerShell and type:
   ```powershell
   python --version
   ```
*   **Linux / macOS**: Open your terminal and type:
   ```bash
   python3 --version
   ```
#### **Troubleshooting:**
*   **"Command not found":** This usually means Python is not installed or the installer didn't add it to your system's `PATH`. If reinstalling on Windows, make sure to check the box that says **"Add Python to PATH"**.
*   **Version < 3.10:** Vivid Chat requires features from newer versions of Python. Please update your installation from python.org.

### 2. Clone the Repository or Download the ZIP
```bash
git clone https://github.com/vividchatapp/vivid
cd vivid
```
### (for non developer types or Windows systems) download the zip
![App Screenshot](assets/downloadzip.jpg)
---
extract the zip 

![App SCreenshot](assets/extractzip.jpg)

it will unzip to a folder called `vivid-main`

![App SCreenshot](assets/extractwindow.jpg)

Rename the folder from `vivid-main` to `vivid`. Right-click the folder and select **Rename** (this is optional but recommended).
```bash
rename vivid-main vivid
```
### 2. Set Up a Virtual Environment (Recommended)

#### Windows
```powershell
python -m venv venv
.\venv\Scripts\activate
```

#### Linux / macOS
```bash
python3 -m venv venv
source venv/bin/activate
```

---

### 3. Install Dependencies
> **Note:** Once the virtual environment is activated, your command prompt (Windows) or terminal (Linux/macOS) should be prefixed with `(venv)`. This indicates that you are working within the isolated virtual environment. See Section 5 for visual examples of how the prompt should look.

```bash
pip install -r requirements.txt
```
---

### 4. Configuration
Copy the sample configuration file to config.yaml and edit it as follows:

   **Windows**
   ```powershell
   copy config.yaml.sample config.yaml
   notepad config.yaml
   ```
   **Linux / macOS**
   ```bash
   cp config.yaml.sample config.yaml
   nano config.yaml
   ```
Update the config.yaml file with the following information:
  - `TELEGRAM_USER_ID`: Your numeric Telegram User ID (get this from `@userinfobot`).
  - `TELEGRAM_TOKENS`: A map of bot names to bot tokens (get tokens from `@BotFather` using `/newbot` or `/mybots` command). Every token configured here will automatically be started as a concurrent bot instance.
  - `PROVIDERS`: List of provider configurations. Each provider has:
    - `name`: Unique identifier
    - `type`: Provider type (`ollama`, `openai_compatible`, `gemini`). NVIDIA NIM uses `openai_compatible`.
    - `url`: API endpoint URL
    - `api_key`: (Optional) API key for authenticated providers
    - `extra_headers`: (Optional) Extra HTTP headers for OpenAI-compatible providers
    - `show_on_provider_list`: (Optional) Whether to show in `.provider` list (default: true)
  - `OLLAMA_NUM_CTX`: Context window size for Ollama (default: 4096)

---

### 5. Run/Restart
Note you must be in the virtual environment `venv`, in order to run the app you should see something like `(venv)` prefixing your command prompt:

Examples
#### linux / macOS
```
(venv) user@raspberrypi:~/vivid $
```
#### windows
```
(venv) PS C:\Dev\vivid>  
```

If you don't see the `(venv)` prefix, you can activate the virtual environment by typing the commands below to activate it:
#### Windows
```powershell dos
.\venv\Scripts\activate
```

#### Linux / macOS
```bash
source venv/bin/activate
```
to run vivid

```bash
python -m system
```

The web setup / config editor runs on **http://localhost:3030/setup** (change the port with the `VIVID_WEB_PORT` environment variable, e.g. `set VIVID_WEB_PORT=8090` on Windows or `VIVID_WEB_PORT=8090 python -m system` on Linux/macOS).

or you can run these wrapper commands that start venv automatically (easier to do this)

#### Windows
```powershell dos
zerver.bat
```

For linux / macOS make sure you make `run_vivid.sh` executable by typing:
```bash
chmod +x zerver.sh
```
this only has to be done once. If you do not do this you probably get the error
`-bash: ./run_vivid.sh: Permission denied`
or something similar


#### Linux / macOS
```bash
./zerver.sh
```

To run in the background (logs to `nohup.out`, PID tracked in `.zerver.pid`):
```bash
./zerver.sh --background
```

Check whether it is already running (exits 0 when running, 1 when not):
```bash
./zerver.sh --status
```

Stop a running instance:
```bash
./zerver.sh --stop
```

Running `./zerver.sh` or `./zerver.sh --background` while an instance is already running will report the existing PID instead of starting a duplicate.
---

## 💾 Session, Context & Status Management

Vivid Chat automatically preserves conversations and bot configuration across restarts and role/story switches.

- **Multi-Bot Concurrency**: Each bot defined under `TELEGRAM_TOKENS` runs concurrently with its own isolated context, active role/story, and configuration.
- **Mutual Exclusion Tracking**: No two bots can use the same role or story simultaneously. Active assignments are tracked in `settings/bot_assignments.json`; claims are released when a bot stops or leaves chat/story mode, stale entries are pruned at startup, and the map is rebuilt from the live bots so a lock from an earlier run cannot block a role.
- **Role/Story Switching & Auto-Reload**:
  - When switching roles or stories, the current conversation context and configuration are automatically saved to disk before loading the target's previous context and status.
  - Role contexts are stored in `chats_stories/chats/chat_context/<role_name>.txt`.
  - Story contexts are stored in `chats_stories/stories/<story_name>/story_context/context.txt`.
  - Context files use the block format:
    ```
    user -----------
    <user message>

    assistant -----------
    <assistant response>
    ```
- **Configuration & Status Storage**:
  - Saved in `.status` JSON files containing the active model, provider, role, mode, active characters/scenes, context limit, and generation options.
  - For roles: stored in `chats_stories/chats/config/<role_name>.status` and `chats_stories/chats/config/.status`.
  - For stories: stored in `chats_stories/stories/<story_name>/.status`.
- **Session Snapshots**:
  - Session file format: `chats_stories/chats/session/[bot_name]_last_session.json`.

### Crash Recovery or Vivid Restart
If the app crashes or is restarted, each bot automatically reloads its last session, restoring provider, model, role/story, characters, scenes, and full context.

---

## 🚀 Commands

Commands are entered in Telegram and are **not stored in context**.
Why '.' dot commands instead of '/' slash commands? This program was written generally for the mobile Telegram app and the '.' is easier to type.\
NOTE: commands documentation (this section) may not be the most up to date. For the most up to date commands, please check `.help` or `.h`
`
### 📖 Help
- `.help` / `.h` — Displays the help menu.

### 🎭 Roles
- `.role` / `.r` — List available role profiles, each marked `SFW` or `NSFW` (from the role sheet's `Content Rating` / `Scene Intensity` / `Adult Age Rule` fields; sheets without rating fields count as SFW).
- `.role [n]` — Switch to a role by index.
- `.role i` / `.role image` / `.r i` / `.r image` — List all roles with their images. Append `s` or `small` (e.g. `.r i s`) for 250px thumbnails, or `vs` (e.g. `.r i vs`) for 150px thumbnails.
- `.reload` — Reload the current role's text file from disk (updates the system prompt in history).
- `.image` — Show images for the current mode: the role image plus the persona image in chat mode, or the story cover plus character images in story mode.
- `.rs [n]` / `.rolesummary [n]` — Summarize the current role profile using a prompt template from `roles_recap.json`.
- `.summary r [n]` / `.summary role [n]` — Unified role summary alias (same as `.rs`).
- `.bio r [n/name]` / `.bio role [n/name]` — Open the gist record for a role (current role if omitted) in the browser and Telegram. Requires the `r`/`role` type parameter so it looks at roles.

### 👤 Personas (user identity)
- `.persona` / `.per` — List personas; `.persona [n]` switches persona.
- `.persona i` / `.persona image` — List all personas with their images. Append `s` or `small` (e.g. `.persona i s`) for 250px thumbnails, or `vs` (e.g. `.persona i vs`) for 150px thumbnails.
- `.bio p [n/name]` / `.bio persona [n/name]` — Open the gist record for a persona (current persona if omitted). Requires the `p`/`persona` type parameter so it looks at personas.
- `.summary per [n]` / `.summary persona [n]` — Summarize the active persona using `personas_recap.json`.

### 👤 Characters
- `.char` — List characters and their active status.
- `.char [n/name] on/off` — Toggle whether a character's bio is included in the system prompt.
- `.char all off` — Deactivate all characters.
- `.char edit [n]` — Get character bio to edit.
- `.char save [name] [text]` — Save or update a character bio file.

### 🎬 Scenes
- `.scene` / `.sc` — List scene settings and their status.
- `.scene [n/name] on/off` — Toggle whether a scene description is included in the system prompt.
- `.scene all off` — Deactivate all scene settings.cene description file.
- `.scene edit [n]` — Get scene description to edit.
- `.scene save [name] [text]` — Save or update a scene description file.

### 🧠 Providers & Models
- `.provider` / `.p` — List configured Ollama (local/online) providers.
- `.provider [n]` — Switch to a different provider.
- `.model` / `.m` — List models available on the current provider.
- `.model [n]` — Switch to a model by index.
- `.mf` / `.modelsfiltered` [name/n/next/prev] — Filter and select models on any provider that exposes a model list (Ollama, OpenRouter, llama.cpp, Gemini, NVIDIA NIM, ...).
- `.think` — Toggle "Think Mode" (adds thinking logic/parameters for supported models).
- `.llmctx [nk]` — Set or show the model context window size (e.g., 8k, 32k).
- `.verbose` / `.v` — Toggle display of latency and message metadata.

### 💾 Conversation & Chats
- `.chat` / `.chats` / `.c` — List saved JSON chat files.
- `.chat save [name]` — Save the current session history and metadata.
- `.chat load [name]` — Load a saved conversation.
- `.clear` — Wipe the current conversation history (keeps the active role). A timestamped backup is written to `chats/backups/` or, in story mode, to the story's `backups/` folder first.
- `.clean` / `.cl` — Back up, wipe memory, and delete messages from the Telegram UI.
- `.mode` / `.mo` [chat/story] — Toggle history behavior (full history vs. assistant-only for context).
- `.recap [n]` — Summarize the current conversation history using a template from `recap.json`.
- `.summary chat [n]` — Unified conversation summary alias (same as `.recap`).
- `.ask [text]` — Ask a question about the conversation history without affecting context.
- `.del` — Delete the last user message and vivid's response from memory.
- `.resend [n]` / `.retry [n]` — Remove the last user message and re-trigger generation; with `n`, retry the LLM up to 4 times, `n` seconds apart, stopping on success.
- `.context [n]` — View or set the sliding context window limit (number of messages sent to LLM).
- `.history [n]` / `.hist [n]` — Show the last `n` messages from the chat history (default 3).
- `.length [n]` / `.l [n]` — Set target response length (~n words); `.length clear` to reset; `.length` to view current setting.

### 📝 Predefined Messages
- `.msg` — List saved predefined messages in the library.
- `.msg [n]` — Send the $n$-th predefined message to the AI.
- `.msg add [text]` — Save a new message to the `messages.json` library.
- `.msg del [n]` — Delete a message by index.
- `.msg edit [n]` — Get the message text pre-formatted for editing.
- `.msg save [n] [text]` — Overwrite an existing message at a specific index.

### ⚙️ Status
- `.status` / `.s` — Show current provider, model, role, active characters/scenes, and session statistics.
- `.verbose` / `.v` — Toggle display of latency and message metadata.
- `.trace [on/off]` — Toggle 'Trace Mode' to write LLM payloads to the context folder.
- `.lazy` / `.lz` — Toggle Lazy Mode.

---

## 📂 Project Structure

```
VividChat/
├── system/            ← all Python code (entry: python -m system)
├── requirements.txt
├── config.yaml
├── config.yaml.sample
├── zerver.sh           ← Linux/macOS launcher
├── zerver.bat          ← Windows launcher
├── chats_stories/     ← roles, stories, context, sessions
├── settings/          ← bot assignments, config
└── README.md
```

---

## 📝 License

Do whatever you want with it.
Built using VS Code + Gemini.

## ▶️ How to Run (Ollama Online Setup)

Vivid Chat works with **Ollama online models**, which require an API key.
This is how I would run it.

## Online Model to Use
**gemma4:31b (58.25 GB)** this gives me the best NSFW roleplay storytelling experience
if it refuses just `.resend`


### 1. Create an Ollama Account

Go to:\
https://ollama.com

Sign up if you don't already have an account.

------------------------------------------------------------------------

### 2. Generate an API Key

1.  Click your profile icon (top-right corner)\
2.  Open **Settings**\
3.  Go to **Keys**\
4.  Click **Generate API Key**\
5.  (Optional) Give it a name\
6.  Click **Create**\
7.  Copy the API key and save it somewhere safe (e.g., Notepad)

------------------------------------------------------------------------

### 3. Add API Key to `config.yaml`

Add your API keys to the `PROVIDERS` section:

``` yaml
PROVIDERS:
  - name: "openrouter"
    type: "openai_compatible"
    url: "https://openrouter.ai/api/v1"
    api_key: "your-openrouter-api-key"
    show_on_provider_list: true
    extra_headers:
      HTTP-Referer: "https://github.com/your-repo"
      X-Title: "Vivid Chat"
  - name: "ollama-online-1"
    type: "ollama"
    url: "https://ollama.com"
    api_key: "your-ollama-api-key"
    show_on_provider_list: true
  - name: "ollama-online-2"
    type: "ollama"
    url: "https://ollama.com"
    api_key: "your-second-ollama-api-key"
    show_on_provider_list: true
  # NVIDIA NIM (build.nvidia.com). Get a key from any model page -> "Get API Key".
  - name: "nvidia"
    type: "openai_compatible"
    url: "https://integrate.api.nvidia.com/v1"
    api_key: "nvapi-your-nvidia-api-key"
    model: "nvidia/nemotron-3-super-120b-a12b"
    show_on_provider_list: true
  # DeepSeek (platform.deepseek.com). OpenAI-compatible; models: deepseek-chat, deepseek-reasoner.
  - name: "deepseek"
    type: "openai_compatible"
    url: "https://api.deepseek.com/v1"
    api_key: "sk-your-deepseek-api-key"
    model: "deepseek-chat"
    show_on_provider_list: true
```

---------------------------------------------------------------------

### 💡 Using Multiple Accounts (Recommended)

Ollama free accounts have usage limits.

To work around this:

-   Create **2 accounts** (for example, using two Gmail addresses)\
-   Generate an API key for each account\
-   Add them to `config.yaml` under the `PROVIDERS` list

This allows you to:

-   Switch between accounts when limits are reached using `.provider [n]`\
-   Continue conversations seamlessly (context is stored locally)

---------------------------------------------------------------------

### 🧠 Notes

-   Context is managed locally, so switching accounts does **not** reset
    your conversation
-   You don't need a powerful machine --- vivid mainly acts as a controller

Example setup:

-   Running on a **Raspberry Pi Zero W** this is what I am doing it works fine
-   Multiple vivid instances connected to Telegram

---------------------------------------------------------------------

### ✅ Summary

-   Create Ollama account(s)\
-   Generate API key(s)\
-   Add them to `config.yaml` under `PROVIDERS`\
-   Run `python -m system`\
-   Switch accounts with `.provider [n]` if limits are reached

### Running locally 
Honestly if you're just intested in NSFW chatting use the online, if not install Ollama and do an `ollama pull [modelname]` I find Gemma 4 models are really good for NSFW roleplay / chatting.