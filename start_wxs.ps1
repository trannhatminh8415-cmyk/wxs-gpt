$env:OLLAMA_MODELS="D:\OllamaModels"
Start-Process "ollama" -ArgumentList "serve" -WindowStyle Minimized
Start-Process "powershell" -ArgumentList "-NoExit", "-Command", "cd D:\VOID-GPT; .\.venv\Scripts\Activate.ps1; uvicorn app.main:app --host 127.0.0.1 --port 8000"
Start-Sleep -Seconds 3
D:\Tools\cloudflared.exe tunnel --url http://127.0.0.1:8000
