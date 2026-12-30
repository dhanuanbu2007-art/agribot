const LOCAL_API_URL = "http://127.0.0.1:8000";
const PROD_API_URL = "https://agriguide-backend-mzok.onrender.com";

const PROXY_ENABLED = import.meta.env.DEV;

const CONFIGURED_API_URL = (
  import.meta.env.VITE_API_URL || ""
).trim();

const BASE_URL = PROXY_ENABLED
  ? ""
  : (CONFIGURED_API_URL || PROD_API_URL);


// --------------------------------------------------
// Helper
// --------------------------------------------------

async function parseResponse(response) {
  let data = null;

  try {
    data = await response.json();
  } catch {
    data = null;
  }

  if (!response.ok) {
    const message =
      data?.detail ||
      data?.message ||
      `Request failed with status ${response.status}`;

    throw new Error(message);
  }

  return data;
}


function buildAuthHeaders(idToken, { includeJson = false, accept = "application/json" } = {}) {
  if (!idToken || typeof idToken !== "string" || !idToken.trim()) {
    throw new Error("Authentication required. Please sign in again.");
  }

  const headers = {
    Authorization: `Bearer ${idToken.trim()}`,
  };

  if (accept) {
    headers.Accept = accept;
  }

  if (includeJson) {
    headers["Content-Type"] = "application/json";
  }

  return headers;
}


// --------------------------------------------------
// Backend health check
// --------------------------------------------------

export async function checkHealth() {
  const response = await fetch(
    `${BASE_URL}/health`,
    {
      method: "GET",
      headers: {
        Accept: "application/json",
      },
    }
  );

  return parseResponse(response);
}


// --------------------------------------------------
// Send chat message
// --------------------------------------------------

export async function sendChatMessage(
  question,
  conversationId,
  idToken = null,
  userMessageId = null,
  assistantMessageId = null
) {
  if (!question || !question.trim()) {
    throw new Error("Question cannot be empty.");
  }

  const headers = buildAuthHeaders(idToken, { includeJson: true });

  const payload = {
    question: question.trim(),
    conversation_id: conversationId,
  };
  if (userMessageId) payload.user_message_id = userMessageId;
  if (assistantMessageId) payload.assistant_message_id = assistantMessageId;

  const response = await fetch(
    `${BASE_URL}/chat`,
    {
      method: "POST",
      headers,
      body: JSON.stringify(payload),
    }
  );

  return parseResponse(response);
}

// --------------------------------------------------
// History Management
// --------------------------------------------------

export async function getHistory(idToken) {
  const response = await fetch(`${BASE_URL}/history`, {
    method: "GET",
    headers: buildAuthHeaders(idToken),
  });
  return parseResponse(response);
}

export async function saveHistory(conversations, idToken) {
  const response = await fetch(`${BASE_URL}/history`, {
    method: "POST",
    headers: buildAuthHeaders(idToken, { includeJson: true }),
    body: JSON.stringify(conversations),
  });
  return parseResponse(response);
}

export async function deleteConversation(conversationId, idToken) {
  const response = await fetch(`${BASE_URL}/history/${encodeURIComponent(conversationId)}`, {
    method: "DELETE",
    headers: buildAuthHeaders(idToken),
  });
  return parseResponse(response);
}


// --------------------------------------------------
// TTS Management
// --------------------------------------------------

export async function generateTamilTTS(text, idToken = null) {
  if (!text || !text.trim()) {
    throw new Error("Text cannot be empty.");
  }

  const response = await fetch(`${BASE_URL}/tts/tamil`, {
    method: "POST",
    headers: buildAuthHeaders(idToken, { includeJson: true, accept: null }),
    body: JSON.stringify({ text: text.trim() }),
  });

  if (!response.ok) {
    let errMsg = `Request failed with status ${response.status}`;
    try {
      const data = await response.json();
      errMsg = data?.detail || data?.message || errMsg;
    } catch {}
    if (response.status === 404) {
      errMsg = "Tamil TTS service endpoint not found on backend (404).";
    }
    throw new Error(errMsg);
  }

  const arrayBuffer = await response.arrayBuffer();
  const blob = new Blob([arrayBuffer], { type: "audio/mpeg" });
  return URL.createObjectURL(blob);
}


// --------------------------------------------------
// Export API configuration
// --------------------------------------------------
// --------------------------------------------------
// Gmail Management
// --------------------------------------------------

export async function getGmailAuthUrl(idToken) {
  const response = await fetch(`${BASE_URL}/auth/google/url`, {
    method: "GET",
    headers: buildAuthHeaders(idToken),
  });

  return parseResponse(response);
}

export async function getGmailStatus(idToken) {
  const response = await fetch(`${BASE_URL}/gmail/status`, {
    method: "GET",
    headers: buildAuthHeaders(idToken),
  });

  return parseResponse(response);
}

export async function getGmailInbox(idToken) {
  const response = await fetch(`${BASE_URL}/gmail/inbox`, {
    method: "GET",
    headers: buildAuthHeaders(idToken),
  });

  return parseResponse(response);
}

export async function sendGmailMessage(idToken, emailData) {
  const response = await fetch(`${BASE_URL}/gmail/send`, {
    method: "POST",
    headers: buildAuthHeaders(idToken, { includeJson: true }),
    body: JSON.stringify(emailData),
  });

  return parseResponse(response);
}

export async function disconnectGmail(idToken) {
  const response = await fetch(`${BASE_URL}/gmail/disconnect`, {
    method: "DELETE",
    headers: buildAuthHeaders(idToken),
  });

  return parseResponse(response);
}

export const API_BASE_URL = BASE_URL;
