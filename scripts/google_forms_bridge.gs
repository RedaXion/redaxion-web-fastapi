/**
 * RedaXion Free Bridge — Google Forms -> GitHub Actions
 *
 * Cómo instalarlo en tu Google Form ("RedaXion - Transcripciones"):
 * 1. Abre tu formulario en modo edición -> menú de 3 puntos (arriba a la derecha) -> "Editor de secuencias de comandos".
 * 2. Borra el código de ejemplo y pega todo este archivo.
 * 3. Reemplaza "PEGA_AQUI_TU_GITHUB_TOKEN" por un Personal Access Token (Fine-grained o Classic con permiso 'repo' / 'contents: write').
 * 4. Guarda (Ctrl+S / Cmd+S).
 * 5. En el menú izquierdo, ve al ícono del reloj ("Activadores" / "Triggers") -> "+ Agregar activador":
 *      - Función a ejecutar: onFormSubmit
 *      - Fuente del evento: Del formulario
 *      - Tipo de evento: Al enviarse el formulario
 *    Acepta los permisos de Google Drive y solicitudes externas.
 */

const GITHUB_OWNER = "RedaXion";
const GITHUB_REPO  = "redaxion-web-fastapi";
const GITHUB_TOKEN = "PEGA_AQUI_TU_GITHUB_TOKEN";

function onFormSubmit(e) {
  const formResponse = e.response;
  const itemResponses = formResponse.getItemResponses();

  let fileId = "";
  let color = "Azul elegante";
  let email = "";

  for (let i = 0; i < itemResponses.length; i++) {
    const title = itemResponses[i].getItem().getTitle().toLowerCase();
    const answer = itemResponses[i].getResponse();

    if (title.includes("audio")) {
      // Las preguntas de tipo "Carga de archivo" devuelven un arreglo de File IDs
      fileId = Array.isArray(answer) ? answer[0] : String(answer);
    } else if (title.includes("color")) {
      color = String(answer).trim();
    } else if (title.includes("correo") || title.includes("email")) {
      email = String(answer).trim();
    }
  }

  if (!fileId || !email) {
    Logger.log("❌ Faltan datos obligatorios. fileId=" + fileId + ", email=" + email);
    return;
  }

  // Dar permiso temporal de lectura con enlace para que GitHub Actions pueda descargarlo
  const file = DriveApp.getFileById(fileId);
  file.setSharing(DriveApp.Access.ANYONE_WITH_LINK, DriveApp.Permission.VIEW);
  const filename = file.getName();

  // Disparar GitHub Actions (repository_dispatch)
  const url = `https://api.github.com/repos/${GITHUB_OWNER}/${GITHUB_REPO}/dispatches`;
  const payload = {
    event_type: "new_audio_order",
    client_payload: {
      file_id: fileId,
      filename: filename,
      color: color,
      email: email
    }
  };

  const options = {
    method: "post",
    contentType: "application/json",
    headers: {
      "Authorization": "Bearer " + GITHUB_TOKEN,
      "Accept": "application/vnd.github+json",
      "X-GitHub-Api-Version": "2022-11-28"
    },
    payload: JSON.stringify(payload),
    muteHttpExceptions: true
  };

  const response = UrlFetchApp.fetch(url, options);
  const code = response.getResponseCode();

  if (code === 204) {
    Logger.log(`✅ Workflow disparado para ${email} | Archivo: ${filename} | Color: ${color}`);
  } else {
    Logger.log(`❌ Error disparando GitHub Actions (HTTP ${code}): ${response.getContentText()}`);
  }
}

/**
 * OPCIONAL (Recomendado para no llenar nunca los 15 GB de Google Drive):
 * Crea un activador por tiempo (diario) apuntando a `limpiarAudiosAntiguos`
 * para mover a la papelera los audios subidos hace más de 48 horas.
 */
function limpiarAudiosAntiguos() {
  const HORAS_RETENCION = 48;
  const limite = new Date(Date.now() - HORAS_RETENCION * 60 * 60 * 1000);
  const form = FormApp.getActiveForm();
  const formFile = DriveApp.getFileById(form.getId());
  const parents = formFile.getParents();
  if (!parents.hasNext()) return;

  const parentFolder = parents.next();
  const subFolders = parentFolder.getFolders();
  let eliminados = 0;

  while (subFolders.hasNext()) {
    const folder = subFolders.next();
    if (folder.getName().toLowerCase().includes("file responses") || folder.getName().toLowerCase().includes("respuestas")) {
      const files = folder.getFiles();
      while (files.hasNext()) {
        const f = files.next();
        if (f.getDateCreated() < limite) {
          f.setTrashed(true);
          eliminados++;
        }
      }
    }
  }
  Logger.log(`🧹 Limpieza Drive completada: ${eliminados} audio(s) antiguo(s) movido(s) a la papelera.`);
}
