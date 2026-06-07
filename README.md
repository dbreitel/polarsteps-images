# Polarsteps Media Downloader

Downloads all photos and videos from Polarsteps trips for specified users.

Uses the unofficial [polarsteps-api](https://github.com/remuzel/polarsteps-api) library.

## Setup

**1. Get your `remember_token`**

Log into [polarsteps.com](https://www.polarsteps.com) in your browser, then open DevTools:
- Chrome: F12 → Application → Cookies → `https://www.polarsteps.com`
- Firefox: Shift+F9 → Storage → Cookies → `https://www.polarsteps.com`

Copy the value of the `remember_token` cookie.

**2. Create a `.env` file**

```
POLARSTEPS_REMEMBER_TOKEN=your_token_here
POLARSTEPS_USERNAMES=username1,username2
```

**3. Install dependencies**

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## Usage

```bash
python download.py
```

Files are saved to:

```
downloads/
└── {username}/
    └── {trip_name}/
        └── {step_name}/
            ├── photo.jpg
            └── video.mp4
```

Re-running is safe — existing files are skipped.

## Notes

- This uses an **unofficial, reverse-engineered API**. Polarsteps may change it at any time.
- The `remember_token` expires when you log out of your browser session.
