# Jewellery Design Finder

Local, traditional-computer-vision proof of concept for retrieving existing jewellery design codes from reference photographs. The application uses Python, Streamlit, OpenCV, Pillow and SQLite; it does not use AI models, cloud services or external APIs.

## Run on Windows

1. Double-click `setup.bat` once.
2. Double-click `start.bat`.

The app binds to `127.0.0.1`. Runtime data is stored under `data/`.

## Developer setup

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
pytest
streamlit run app.py --server.address 127.0.0.1
```

Scores are retrieval scores, not probabilities. Synthetic fixtures in tests validate software behavior only; real identification accuracy requires a labelled jewellery dataset.
