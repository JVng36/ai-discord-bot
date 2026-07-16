# Starts the local GPT-SoVITS API server that the gptsovits voice engine
# talks to (http://127.0.0.1:9880). Leave the window open while the bot runs;
# Ctrl+C to stop. Safe to run before or after the bot starts — she fails
# soft (silent in VC) whenever the server is down.

$SovitsHome = "F:\Code\GPT-SoVITS\GPT-SoVITS-v2pro-20250604"   # adjust if you move it

if (-not (Test-Path "$SovitsHome\api_v2.py")) {
    Write-Error "GPT-SoVITS not found at $SovitsHome (edit `$SovitsHome in this script)"
    exit 1
}

# The runtime's torch was upgraded to 2.7.1+cu128 (RTX 50-series support).
# Newer torch defaults to weights_only checkpoint loading, which the packaged
# SoVITS code may predate — this restores the old behavior for its own
# trusted, locally-bundled model files only.
$env:TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD = "1"

Set-Location $SovitsHome
& .\runtime\python.exe api_v2.py -a 127.0.0.1 -p 9880 -c GPT_SoVITS\configs\tts_infer.yaml
