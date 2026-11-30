#!/usr/bin/env python3
"""Transcribe el audio de una reunión con OpenAI (gpt-4o-transcribe-diarize, que separa hablantes; whisper-1 de respaldo).
Uso: transcribir.py <dir> [archivo-de-audio]   (por defecto <dir>/audio.webm)
Deja <dir>/transcripcion.txt con líneas "[hh:mm:ss] A: texto" y <dir>/transcripcion.json con los segmentos.
El audio se pasa a opus mono 16 kHz y se corta en partes de 20 min (límite de 25 MB por archivo de la API).
La clave sale de OPENAI_WHISPER_KEY en ~/.hermes/.env y nunca se imprime."""
import json, subprocess, sys, time, urllib.request, uuid
from pathlib import Path

ENV = Path.home() / ".hermes" / ".env"
PARTE_S = 20 * 60


def clave():
    for l in ENV.read_text().splitlines():
        if l.startswith("OPENAI_WHISPER_KEY="):
            return l.split("=", 1)[1].strip()
    sys.exit("falta OPENAI_WHISPER_KEY en ~/.hermes/.env")


def multipart(campos, archivo):
    b = uuid.uuid4().hex
    out = b""
    for k, v in campos.items():
        out += f"--{b}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode()
    out += (f"--{b}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{archivo.name}\"\r\n"
            f"Content-Type: audio/ogg\r\n\r\n").encode() + archivo.read_bytes() + f"\r\n--{b}--\r\n".encode()
    return out, f"multipart/form-data; boundary={b}"


def api(campos, archivo):
    cuerpo, ctype = multipart(campos, archivo)
    for intento in range(3):
        req = urllib.request.Request("https://api.openai.com/v1/audio/transcriptions", data=cuerpo,
                                     headers={"Authorization": f"Bearer {clave()}", "Content-Type": ctype})
        try:
            with urllib.request.urlopen(req, timeout=900) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            err = e.read().decode()[:300]
            if e.code < 500 and e.code != 429:
                raise RuntimeError(f"OpenAI {e.code}: {err}")
        except Exception as e:  # red: reintenta
            err = str(e)
        time.sleep(10 * (intento + 1))
    raise RuntimeError(f"OpenAI falló 3 veces: {err}")


def duracion(f):
    o = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(f)],
                       capture_output=True, text=True).stdout.strip()
    try:
        return float(o)
    except ValueError:
        return 0.0


def hms(s):
    s = int(s)
    return f"{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}"


def main():
    d = Path(sys.argv[1])
    src = Path(sys.argv[2]) if len(sys.argv) > 2 else d / "audio.webm"
    pistas = sorted(d.glob("pista-*.webm"))
    if len(sys.argv) <= 2 and pistas:  # el bot graba una pista por cada audio remoto de Meet: se mezclan acá
        src = d / "mezcla.ogg"
        ins = [x for p in pistas for x in ("-i", str(p))]
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", *ins, "-filter_complex",
                        f"amix=inputs={len(pistas)}:duration=longest:normalize=0", "-ac", "1", "-ar", "16000",
                        "-c:a", "libopus", "-b:a", "32k", str(src)], check=True)
    partes = d / "partes"
    partes.mkdir(exist_ok=True)
    for p in partes.glob("*.ogg"):
        p.unlink()
    # webm de MediaRecorder sin duración en la cabecera: ffmpeg lo reempaqueta bien al recodificar
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", str(src), "-vn", "-ac", "1", "-ar", "16000", "-c:a", "libopus",
                    "-b:a", "24k", "-f", "segment", "-segment_time", str(PARTE_S), "-reset_timestamps", "1",
                    str(partes / "p%03d.ogg")], check=True)
    segs, total = [], 0.0
    for i, p in enumerate(sorted(partes.glob("p*.ogg"))):
        off = i * PARTE_S
        modelo = "gpt-4o-transcribe-diarize"
        try:
            j = api({"model": modelo, "language": "es", "response_format": "diarized_json", "chunking_strategy": "auto"}, p)
            for s in j.get("segments") or []:
                # los hablantes se nombran por parte: P2-A no es necesariamente el A de la parte 1
                spk = s.get("speaker") or "?"
                segs.append({"t": off + float(s.get("start") or 0), "fin": off + float(s.get("end") or 0),
                             "hablante": spk if i == 0 else f"P{i + 1}-{spk}", "texto": (s.get("text") or "").strip()})
        except RuntimeError as e:
            print(f"diarize falló en {p.name} ({e}); uso whisper-1", file=sys.stderr)
            modelo = "whisper-1"
            j = api({"model": modelo, "language": "es", "response_format": "verbose_json"}, p)
            for s in j.get("segments") or []:
                segs.append({"t": off + float(s.get("start") or 0), "fin": off + float(s.get("end") or 0),
                             "hablante": "?", "texto": (s.get("text") or "").strip()})
        total += duracion(p)
    # junta segmentos seguidos del mismo hablante
    lineas = []
    for s in segs:
        if not s["texto"]:
            continue
        if lineas and lineas[-1]["hablante"] == s["hablante"] and s["t"] - lineas[-1]["fin"] < 4:
            lineas[-1]["texto"] += " " + s["texto"]
            lineas[-1]["fin"] = s["fin"]
        else:
            lineas.append(dict(s))
    (d / "transcripcion.json").write_text(json.dumps({"duracion_s": round(total), "segmentos": lineas}, ensure_ascii=False, indent=1))
    (d / "transcripcion.txt").write_text("\n".join(f"[{hms(s['t'])}] {s['hablante']}: {s['texto']}" for s in lineas) + "\n")
    print(json.dumps({"duracion_s": round(total), "lineas": len(lineas), "palabras": sum(len(s["texto"].split()) for s in lineas)}))


if __name__ == "__main__":
    main()
