FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONPATH=/srv
WORKDIR /srv
COPY requirements.txt /srv/luma_voice/requirements.txt
RUN pip install --no-cache-dir -r /srv/luma_voice/requirements.txt
# Parakeet TDT 0.6B v2 (int8, ~650 MB): local English speech recognition.
ARG MODEL_URL=https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8.tar.bz2
RUN python - <<PY
import tarfile, urllib.request, shutil, pathlib
dst = pathlib.Path("/models"); dst.mkdir(exist_ok=True)
path, _ = urllib.request.urlretrieve("${MODEL_URL}", "/tmp/model.tar.bz2")
with tarfile.open(path) as t:
    t.extractall(dst, filter="data")
pathlib.Path(path).unlink()
src = next(dst.glob("sherpa-onnx-nemo-parakeet-*"))
src.rename(dst / "parakeet")
shutil.rmtree(dst / "parakeet" / "test_wavs", ignore_errors=True)
PY
COPY __init__.py __main__.py app.py asr.py brain.py match.py /srv/luma_voice/
RUN useradd --system --uid 10002 lumavoice
USER lumavoice
ENV LUMA_VOICE_MODEL_DIR=/models/parakeet
EXPOSE 8766
CMD ["python", "-m", "luma_voice"]
