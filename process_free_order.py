#!/usr/bin/env python3
"""
process_free_order.py — Pipeline 100% gratuito de RedaXion para GitHub Actions.

Flujo:
  1. Descarga el audio desde Google Drive (por file_id o URL) o cualquier URL directa.
  2. Transcribe el audio en cascada gratuita:
       Deepgram nova-2 ($200 créditos gratis) -> Groq Whisper (gratis) -> AssemblyAI
  3. Corrige y estructura el texto en cascada gratuita (FREE_MODE=true):
       Google Gemini Free -> Groq Llama Free
  4. Genera el DOCX con el color elegido (+ diagramas gratis vía Kroki) y lo convierte a PDF.
  5. Envía DOCX + PDF al correo del usuario usando Gmail SMTP (gratis).

Uso:
  python process_free_order.py \
      --file-id "1AbCdEfGhIjKlMnOpQrStUvWxYz" \
      --color "Azul elegante" \
      --email "usuario@gmail.com" \
      --filename "clase_cardiologia.m4a"
"""

import argparse
import os
import re
import sys
import tempfile
import uuid
import requests
from dotenv import load_dotenv

load_dotenv()

# Forzar modo 100% gratuito por defecto en este pipeline
os.environ.setdefault("FREE_MODE", "true")

from services.transcription import transcribir_audio_local
from services.text_processing import procesar_txt_con_chatgpt
from services.formatting import guardar_como_docx
from services.premium_pdf import (
    identificar_materia_y_titulo,
    generar_diagramas_kroki,
    compile_premium_pdf,
)
from services.delivery import enviar_correo_con_adjuntos, enviar_notificacion_error


def _sanitize_filename(name: str) -> str:
    base = os.path.splitext(os.path.basename(name or "transcripcion"))[0]
    cleaned = re.sub(r"[^a-zA-Z0-9áéíóúÁÉÍÓÚñÑ _-]", "", base).strip()
    return cleaned or "transcripcion"


def _optimizar_audio_ffmpeg(input_path: str, dest_dir: str) -> str:
    """
    Si el archivo es un video (.mp4/.mov/.mkv/.webm) o pesa más de 15 MB,
    extrae y comprime solo la pista de voz a MP3 mono 32 kbps (16 kHz).
    Un video de 400 MB (1 hora) queda en ~14 MB: sube 25x más rápido a Deepgram
    y cabe directo en Groq Whisper sin timeouts.
    """
    import subprocess
    ext = os.path.splitext(input_path)[1].lower()
    size_mb = os.path.getsize(input_path) / (1024 * 1024)
    is_video = ext in (".mp4", ".mov", ".m4v", ".mkv", ".avi", ".webm")

    if not is_video and size_mb <= 15 and ext in (".mp3", ".m4a", ".wav", ".ogg", ".flac"):
        return input_path

    out_mp3 = os.path.join(dest_dir, "audio_optimizado.mp3")
    print(f"🗜️ Optimizando audio con ffmpeg ({size_mb:.1f} MB, {ext}) -> MP3 mono 32kbps...")
    res = subprocess.run(
        ["ffmpeg", "-y", "-i", input_path, "-vn", "-ac", "1", "-ar", "16000", "-b:a", "32k", out_mp3],
        capture_output=True,
        text=True,
    )
    if res.returncode == 0 and os.path.exists(out_mp3) and os.path.getsize(out_mp3) > 5000:
        new_mb = os.path.getsize(out_mp3) / (1024 * 1024)
        print(f"✅ Audio optimizado: {size_mb:.1f} MB → {new_mb:.1f} MB")
        return out_mp3

    print(f"⚠️ ffmpeg no pudo optimizar ({res.stderr[:120]}); se usará el archivo original.")
    return input_path


def descargar_audio(file_id: str = None, audio_url: str = None, filename: str = None, dest_dir: str = "/tmp") -> str:
    """
    Descarga el audio desde Google Drive (maneja archivos grandes y aviso de virus)
    o desde una URL directa, y luego lo optimiza con ffmpeg para evitar timeouts.
    """
    ext = os.path.splitext(filename or "")[1] or ".m4a"
    out_path = os.path.join(dest_dir, f"audio_input{ext}")

    if file_id:
        print(f"📥 Descargando audio desde Google Drive (ID: {file_id})...")
        direct_url = f"https://drive.usercontent.google.com/download?id={file_id}&export=download&confirm=t"
        try:
            with requests.get(direct_url, stream=True, timeout=300) as r:
                r.raise_for_status()
                with open(out_path, "wb") as f:
                    for chunk in r.iter_content(chunk_size=1024 * 1024):
                        if chunk:
                            f.write(chunk)
            with open(out_path, "rb") as f:
                head = f.read(200).lower()
            if os.path.getsize(out_path) > 1000 and b"<!doctype html" not in head and b"<html" not in head:
                print(f"✅ Audio descargado: {out_path} ({os.path.getsize(out_path)/(1024*1024):.2f} MB)")
                return _optimizar_audio_ffmpeg(out_path, dest_dir)
            print("⚠️ Descarga directa devolvió HTML o archivo vacío, probando gdown...")
        except Exception as e:
            print(f"⚠️ Descarga directa falló ({e}), probando gdown...")

        try:
            import gdown
            url = f"https://drive.google.com/uc?id={file_id}"
            downloaded = gdown.download(url, out_path, quiet=False)
            if downloaded and os.path.exists(downloaded) and os.path.getsize(downloaded) > 1000:
                print(f"✅ Audio descargado con gdown: {downloaded} ({os.path.getsize(downloaded)/(1024*1024):.2f} MB)")
                return _optimizar_audio_ffmpeg(downloaded, dest_dir)
        except Exception as e:
            print(f"⚠️ gdown falló: {e}")

        raise RuntimeError(
            "No se pudo descargar el audio desde Google Drive. "
            "Verifica que el archivo tenga permiso de lectura ('Cualquier persona con el enlace')."
        )

    if not audio_url:
        raise ValueError("Debes proporcionar --file-id o --audio-url")

    print(f"📥 Descargando audio desde URL: {audio_url[:80]}...")
    with requests.get(audio_url, stream=True, timeout=300) as r:
        r.raise_for_status()
        with open(out_path, "wb") as f:
            for chunk in r.iter_content(chunk_size=1024 * 1024):
                if chunk:
                    f.write(chunk)

    size_bytes = os.path.getsize(out_path)
    if size_bytes < 1000:
        raise RuntimeError(f"El archivo descargado es demasiado pequeño ({size_bytes} bytes).")

    print(f"✅ Audio descargado: {out_path} ({size_bytes/(1024*1024):.2f} MB)")
    return _optimizar_audio_ffmpeg(out_path, dest_dir)


def main():
    parser = argparse.ArgumentParser(description="Pipeline gratuito de transcripción RedaXion")
    parser.add_argument("--file-id", default="", help="ID del archivo en Google Drive")
    parser.add_argument("--audio-url", default="", help="URL directa del archivo de audio (opcional si hay --file-id)")
    parser.add_argument("--color", default="Azul elegante", help="Esquema de color (ej. 'Azul elegante', 'Verde elegante', 'Rojo elegante')")
    parser.add_argument("--email", required=True, help="Correo electrónico del destinatario")
    parser.add_argument("--filename", default="audio.m4a", help="Nombre original del archivo de audio")
    args = parser.parse_args()

    orden_id = str(uuid.uuid4())[:8]
    color_normalizado = (args.color or "Azul elegante").strip().lower()
    email = args.email.strip()
    nombre_base = _sanitize_filename(args.filename)

    print("=" * 70)
    print(f"🚀 REDAXION FREE PIPELINE — Orden #{orden_id}")
    print(f"   Correo : {email}")
    print(f"   Color  : {args.color} (normalizado: {color_normalizado})")
    print(f"   Archivo: {args.filename}")
    print("=" * 70)

    work_dir = tempfile.mkdtemp(prefix=f"redaxion_{orden_id}_")

    try:
        # 1. Descargar audio
        audio_path = descargar_audio(
            file_id=args.file_id.strip() or None,
            audio_url=args.audio_url.strip() or None,
            filename=args.filename,
            dest_dir=work_dir,
        )

        # 2. Transcribir (Deepgram -> Groq Whisper -> AssemblyAI)
        print("\n🎙️ PASO 1/4: Transcribiendo audio...")
        raw_transcript = transcribir_audio_local(
            file_path=audio_path,
            cliente_email=email,
            orden_id=orden_id,
        )
        raw_txt_path = os.path.join(work_dir, f"{nombre_base}_raw.txt")
        with open(raw_txt_path, "w", encoding="utf-8") as f:
            f.write(raw_transcript)
        print(f"✅ Transcripción cruda guardada ({len(raw_transcript.split())} palabras).")

        # 3. Detectar materia/título y corregir estilo con IA gratuita (Gemini Free -> Groq Free)
        print("\n🧠 PASO 2/4: Identificando título y estructurando documento académico...")
        info = identificar_materia_y_titulo(raw_transcript, nombre_base)
        texto_formateado = procesar_txt_con_chatgpt(raw_txt_path)

        # 4. Generar esquemas conceptuales Kroki (una sola vez, reutilizados en PDF + DOCX)
        print(f"\n📄 PASO 3/4: Generando esquemas, PDF Editorial Premium y DOCX en '{color_normalizado}'...")
        diagram_map = generar_diagramas_kroki(
            academic_text=texto_formateado,
            color_theme=color_normalizado,
            work_dir=work_dir,
            max_visuals=7,
        )

        pdf_path = os.path.join(work_dir, f"RedaXion_{nombre_base}.pdf")
        compile_premium_pdf(
            academic_text=texto_formateado,
            pdf_path=pdf_path,
            color_theme=color_normalizado,
            info=info,
            diagram_map=diagram_map,
            fallback_title=nombre_base,
        )

        docx_path = os.path.join(work_dir, f"RedaXion_{nombre_base}.docx")
        guardar_como_docx(
            texto=f"## {info.get('titulo_documento', nombre_base)}\n\n{texto_formateado}",
            path_salida=docx_path,
            color=color_normalizado,
            columnas="simple",
            pregenerated_visuals=diagram_map,
        )

        adjuntos = [p for p in (docx_path, pdf_path) if p and os.path.exists(p)]
        if not adjuntos:
            raise RuntimeError("No se pudo generar ningún archivo de salida (DOCX/PDF).")

        # Guardar copia en ./output para que GitHub Actions también los suba como Artifact de respaldo
        import shutil
        out_dir = os.path.join(os.getcwd(), "output")
        os.makedirs(out_dir, exist_ok=True)
        for p in adjuntos:
            shutil.copy2(p, os.path.join(out_dir, os.path.basename(p)))

        # 5. Enviar por correo (Gmail SMTP gratis)
        print(f"\n📧 PASO 4/4: Enviando {len(adjuntos)} archivo(s) a {email}...")
        asunto = f"✨ Tu transcripción de RedaXion está lista ({nombre_base})"
        cuerpo = (
            f"¡Hola!\n\n"
            f"Tu audio \"{args.filename}\" ya fue transcrito y formateado con el estilo {args.color}.\n\n"
            f"Adjunto encontrarás tu documento en formato Word (.docx) y PDF (.pdf), listo para estudiar.\n\n"
            f"¡Mucho éxito en tu estudio!\n"
            f"— Equipo RedaXion\n"
        )
        enviar_correo_con_adjuntos(
            destinatario=email,
            asunto=asunto,
            cuerpo=cuerpo,
            lista_archivos=adjuntos,
        )

        print("\n" + "=" * 70)
        print(f"🎉 ¡ORDEN #{orden_id} COMPLETADA Y ENVIADA CON ÉXITO!")
        print("=" * 70)

    except Exception as e:
        print(f"\n❌ ERROR CRÍTICO en orden #{orden_id}: {e}")
        enviar_notificacion_error(
            orden_id=orden_id,
            error_message=str(e),
            error_type="free_pipeline",
            customer_email=email,
        )
        sys.exit(1)


if __name__ == "__main__":
    main()
