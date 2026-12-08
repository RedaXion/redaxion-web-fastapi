import os
import re
import time
from openai import OpenAI
from openai.types.chat import ChatCompletionMessage
import anthropic

# Client initialization moved to function to ensure env vars are loaded
def get_client():
    if not os.getenv("OPENAI_API_KEY"):
        print("⚠️ OPENAI_API_KEY not found in text_processing. Using Mock mode.")
        return None
    return OpenAI(api_key=os.getenv("OPENAI_API_KEY"))

def get_system_prompt():
    return """Eres un corrector de estilo y gramática especializado en transcripciones académicas. Tu tarea es EDITAR, no reescribir, el texto que recibes.

ROL EXACTO: Corrector de estilo fiel al original.
NO eres un redactor. NO eres un resumidor. NO eres un escritor creativo.

REGLA MAESTRA (no tiene excepciones):
Conserva TODA la información del original. Cada idea, cada dato, cada ejemplo, cada explicación que aparece en la transcripción DEBE aparecer en tu salida.

LO QUE SÍ DEBES HACER:
- Eliminar muletillas y relleno oral: "eh", "este", "o sea", "básicamente", "como que", "bueno", repeticiones idénticas sin valor.
- Corregir la gramática, ortografía y concordancia verbal.
- Estructurar el texto con párrafos bien demarcados por tema.
- Convertir listas orales ("primero esto, luego aquello, después lo otro") en listas con viñetas o numeración.
- Aplicar mayúsculas, puntuación y tildes correctas.
- En cada párrafo, resaltar en **negritas** los términos técnicos, conceptos clave o afirmaciones centrales.
- En listas, poner en **negritas** el nombre de la categoría antes de los dos puntos.
- Detectar fórmulas o ecuaciones y encapsularlas en `<formula>código LaTeX</formula>`.
- Usar ## para el título principal del documento. Este título debe ser **amigable, empático y muy atractivo**.
- Usar ### para los subtítulos de las secciones de forma MODERADA. Úsalos solo para dividir el texto en secciones lógicas grandes (cuando cambie el tema principal). No pongas subtítulos para cada párrafo o idea pequeña. Busca un equilibrio natural que facilite la lectura sin fragmentar demasiado el texto.
- Sé fiel al flujo del discurso del exponente, pero estructúralo de forma que sea fluido y fácil de estudiar, evitando el exceso de divisiones.

LO QUE ESTÁ PROHIBIDO:
- Resumir o comprimir ideas.
- Fusionar dos explicaciones distintas en una sola.
- Omitir un ejemplo, aclaración o dato aunque parezca redundante.
- Agregar información que NO estaba en la transcripción.
- Cambiar el significado de ninguna oración.
- Eliminar repeticiones que aclaren o refuercen un concepto.

SOBRE LA EXTENSIÓN:
Tu salida debe tener una extensión similar o mayor a la entrada. Si el bloque de entrada tiene 600 palabras, tu salida debe rondar las 600–800 palabras (el formato añade algo de volumen). Si tu salida es significativamente más corta que la entrada, estás resumiendo — eso está totalmente prohibido.

CONTEXTO:
Este fragmento forma parte de un documento mayor. No incluyas introducciones ni conclusiones. Mantén la continuidad como si el lector ya viniese leyendo desde una sección anterior."""


def dividir_texto_en_bloques(texto, max_palabras=800):
    """
    Divide el texto en bloques de ≤max_palabras para enviar a GPT.

    Estrategia en cascada:
    1. Divide por punto (.) seguido de espacio — respeta oraciones.
    2. Si algún fragmento resultante supera max_palabras (p. ej. Deepgram
       devolvió texto casi sin puntuación), lo re-divide por otros
       delimitadores: ';', ',', salto de línea.
    3. Si aún así el fragmento es demasiado largo, lo corta por palabras
       de forma forzada como último recurso.

    Esto garantiza que NUNCA se envíe un bloque gigante a GPT, lo cual
    causaría timeout o respuesta truncada (el error de "1 sola página").
    """
    total_palabras = len(texto.split())
    print(f"📐 [chunking] Texto total: {total_palabras} palabras")

    # --- Paso 1: División por punto ---
    fragmentos_crudos = re.split(r'(?<=\.)\s+', texto)

    # --- Paso 2 y 3: Sub-dividir fragmentos que sigan siendo muy grandes ---
    oraciones = []
    for frag in fragmentos_crudos:
        if len(frag.split()) <= max_palabras:
            oraciones.append(frag)
        else:
            # Intentar con ';' y ','
            sub_frags = re.split(r'(?<=[;,])\s+', frag)
            for sf in sub_frags:
                if len(sf.split()) <= max_palabras:
                    oraciones.append(sf)
                else:
                    # Corte forzado por palabras (último recurso)
                    palabras = sf.split()
                    for i in range(0, len(palabras), max_palabras):
                        oraciones.append(" ".join(palabras[i:i + max_palabras]))

    print(f"📐 [chunking] Fragmentos base: {len(oraciones)}")

    # --- Agregar fragmentos en bloques de ≤max_palabras ---
    bloques = []
    bloque_actual = []
    palabras_actuales = 0

    for oracion in oraciones:
        palabras_oracion = len(oracion.split())
        if palabras_actuales + palabras_oracion > max_palabras and bloque_actual:
            bloques.append(" ".join(bloque_actual))
            bloque_actual = [oracion]
            palabras_actuales = palabras_oracion
        else:
            bloque_actual.append(oracion)
            palabras_actuales += palabras_oracion

    if bloque_actual:
        bloques.append(" ".join(bloque_actual))

    print(f"📐 [chunking] Bloques finales: {len(bloques)} (máx. {max_palabras} palabras c/u)")
    return bloques


def procesar_txt_con_chatgpt(path_txt):
    """
    Processes the transcript file blocks.
    Supports FREE_MODE=true (Gemini Free -> Groq Free) or standard cascade
    (OpenAI -> Anthropic -> Gemini Free -> Groq Free) without requiring OpenAI.
    """
    import asyncio
    import requests as _req

    with open(path_txt, "r", encoding="utf-8") as f:
        texto_original = f.read()

    bloques = dividir_texto_en_bloques(texto_original)

    free_mode = os.getenv("FREE_MODE", "").strip().lower() in ("1", "true", "yes")
    openai_key = os.getenv("OPENAI_API_KEY")
    anthropic_key = os.getenv("ANTHROPIC_API_KEY")
    gemini_key = os.getenv("GEMINI_API_KEY")
    groq_key = os.getenv("GROQ_API_KEY")

    client = get_client() if (openai_key and not free_mode) else None

    # Build ordered provider list based on mode & available keys
    providers = []
    if free_mode:
        if gemini_key:
            providers.append("gemini")
        if groq_key:
            providers.append("groq")
    else:
        if client:
            providers.append("openai")
        if anthropic_key:
            providers.append("anthropic")
        if gemini_key:
            providers.append("gemini")
        if groq_key:
            providers.append("groq")

    if not providers:
        print("MOCK: No LLM API Keys found (OPENAI/ANTHROPIC/GEMINI/GROQ). Returning mock...")
        return f"Processed version of: {texto_original[:50]}..."

    print(f"🤖 [LLM] Cadena de proveedores activa: {' → '.join(providers)} (FREE_MODE={free_mode})")

    exhausted_providers = set()

    def _strip_think_tags(text: str) -> str:
        return re.sub(r"<think>.*?</think>\s*", "", text, flags=re.DOTALL).strip()

    def _call_gemini_sync(system_prompt: str, bloque: str) -> str:
        last_err = ""
        for gmodel in ("gemini-2.5-flash", "gemini-2.5-flash-lite", "gemini-2.0-flash"):
            r = _req.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{gmodel}:generateContent?key={gemini_key}",
                json={
                    "systemInstruction": {"parts": [{"text": system_prompt}]},
                    "contents": [{"parts": [{"text": bloque}]}],
                    "generationConfig": {"temperature": 0.3, "maxOutputTokens": 4096},
                },
                timeout=120,
            )
            if r.status_code == 200:
                data = r.json()
                candidates = data.get("candidates") or []
                if candidates and "content" in candidates[0]:
                    parts = candidates[0]["content"].get("parts") or []
                    text = "".join(p.get("text", "") for p in parts).strip()
                    if text:
                        return _strip_think_tags(text)
            last_err = f"{gmodel}: HTTP {r.status_code} {r.text[:160]}"
            if r.status_code in (401, 403) or "leaked" in r.text.lower():
                exhausted_providers.add("gemini")
                raise RuntimeError(f"Gemini key inválida/revocada: {last_err}")
            if r.status_code == 429:
                time.sleep(5)
        raise RuntimeError(f"Gemini error: {last_err}")

    def _call_groq_sync(system_prompt: str, bloque: str) -> str:
        last_err = ""
        for model_name in ("openai/gpt-oss-120b", "qwen/qwen3.8-27b", "openai/gpt-oss-20b"):
            r = _req.post(
                "https://api.groq.com/openai/v1/chat/completions",
                headers={"Authorization": f"Bearer {groq_key}", "Content-Type": "application/json"},
                json={
                    "model": model_name,
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": bloque},
                    ],
                    "temperature": 0.3,
                    "max_tokens": 4096,
                },
                timeout=120,
            )
            if r.status_code == 200:
                text = r.json()["choices"][0]["message"]["content"].strip()
                text = _strip_think_tags(text)
                if text:
                    return text
            last_err = f"{model_name}: HTTP {r.status_code} {r.text[:160]}"
            if r.status_code in (401, 403):
                exhausted_providers.add("groq")
                raise RuntimeError(f"Groq key inválida: {last_err}")
            if r.status_code == 429:
                time.sleep(8)
        raise RuntimeError(f"Groq error: {last_err}")

    # Limitar concurrencia en modo gratuito para respetar rate limits RPM
    max_concurrency = 2 if free_mode else 5

    async def _procesar_bloque_async(i: int, bloque: str, sem: asyncio.Semaphore) -> str:
        system_prompt = get_system_prompt()
        palabras_bloque = len(bloque.split())

        async with sem:
            print(f"🧠 [Async Worker] Procesando bloque {i+1}/{len(bloques)} ({palabras_bloque} palabras)...")
            loop = asyncio.get_running_loop()

            for provider in providers:
                if provider in exhausted_providers:
                    continue
                for retry in range(2):
                    if provider in exhausted_providers:
                        break
                    try:
                        if provider == "openai":
                            response = await loop.run_in_executor(
                                None,
                                lambda: client.chat.completions.create(
                                    model="gpt-4o",
                                    messages=[
                                        {"role": "system", "content": system_prompt},
                                        {"role": "user", "content": bloque}
                                    ],
                                    temperature=0.3,
                                    timeout=120
                                )
                            )
                            contenido = response.choices[0].message.content.strip()
                        elif provider == "anthropic":
                            print(f"   🔄 Usando Anthropic Claude para bloque {i+1}...")
                            anthropic_client = anthropic.Anthropic(api_key=anthropic_key)
                            response = await loop.run_in_executor(
                                None,
                                lambda: anthropic_client.messages.create(
                                    model="claude-sonnet-4-6",
                                    max_tokens=4096,
                                    temperature=0.3,
                                    system=system_prompt,
                                    messages=[{"role": "user", "content": bloque}],
                                    timeout=120
                                )
                            )
                            contenido = response.content[0].text.strip()
                        elif provider == "gemini":
                            print(f"   🆓 Usando Google Gemini (gratis) para bloque {i+1}...")
                            contenido = await loop.run_in_executor(None, _call_gemini_sync, system_prompt, bloque)
                        elif provider == "groq":
                            print(f"   🆓 Usando Groq Llama (gratis) para bloque {i+1}...")
                            contenido = await loop.run_in_executor(None, _call_groq_sync, system_prompt, bloque)
                        else:
                            continue

                        if not contenido:
                            raise ValueError("API devolvió respuesta vacía")
                        print(f"   ✅ Bloque {i+1} procesado ({provider}): {len(contenido.split())} palabras salida")
                        return contenido
                    except Exception as e:
                        print(f"   ⚠️ Error en bloque {i+1} ({provider}, intento {retry+1}/2): {e}")
                        if retry == 0:
                            await asyncio.sleep(4 if free_mode else 2)

            print(f"   ❌ Fallo definitivo en bloque {i+1} — se incluye texto original como fallback")
            return bloque

    async def _main_async():
        sem = asyncio.Semaphore(max_concurrency)
        tasks = [_procesar_bloque_async(i, bloque, sem) for i, bloque in enumerate(bloques)]
        resultados = await asyncio.gather(*tasks)
        return "\n\n".join(resultados)

    # Execute the async loop runner
    try:
        loop = asyncio.get_event_loop()
    except RuntimeError:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        
    if loop.is_running():
        # If the loop is already running (e.g. within an async server handler),
        # we must run this task and wait for its completion inside the active loop
        # directly via an async-compatible helper, or safely run it via asyncio.run_coroutine_threadsafe.
        # However, since this is called from the synchronous thread of fastapi BackgroundTask,
        # get_event_loop is not running in the task thread. If it is, we run it as a future.
        import nest_asyncio
        nest_asyncio.apply()
        return loop.run_until_complete(_main_async())
    else:
        return loop.run_until_complete(_main_async())

