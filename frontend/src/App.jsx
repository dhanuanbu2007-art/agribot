import { useEffect, useMemo, useRef, useState } from "react";
import { onAuthStateChanged, signOut } from "firebase/auth";
import { Leaf } from "lucide-react";

import { auth } from "./firebase";
import Auth from "./components/Auth";
import Header from "./components/Header";
import Sidebar from "./components/Sidebar";
import ChatWindow from "./components/ChatWindow";
import ChatInput from "./components/ChatInput";
import {
  sendChatMessage,
  checkHealth,
  getHistory,
  saveHistory,
  deleteConversation,
  getEmailHealth,
  getCentralGmailAuthUrl,
  createEmailDraft,
  updateEmailDraft,
  cancelEmailDraft,
  sendEmailDraft,
  analyzeEmailIntent,
  generateEmailDraft,
} from "./services/api";
import "./app.css";

// ─────────────────────────────────────────────────────────────────────────────
// Helpers
// ─────────────────────────────────────────────────────────────────────────────

function createNewConversation() {
  return {
    id: crypto.randomUUID(),
    title: "New conversation",
    messages: [],
    createdAt: Date.now(),
    updatedAt: Date.now(),
  };
}

function getTitle(question) {
  const q = question.trim();
  if (!q) return "New conversation";
  return q.length <= 36 ? q : `${q.slice(0, 36)}...`;
}

const EMAIL_ADDRESS_REGEX = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
const INLINE_EMAIL_REGEX = /[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}/;
const EMAIL_CANCEL_REGEX =
  /^(?:cancel|stop|abort|never\s*mind|exit|quit|ரத்து|நிறுத்து|vendaam|venam)(?:\s+(?:it|this|email|draft|sending))?[.!]*$/i;
const SKIP_REGEX = /^(?:skip|next|no|none|na|n\/a|pass|தவிர்|இல்லை|illa|illai|theriyala)[.!]*$/i;
const READY_REGEX = /^(?:done|ready|generate|prepare|create draft|finish|send now|போதும்|தயார்|podhum)[.!]*$/i;

const DISCUSSION_STEPS = [
  { key: "district", optional: false },
  { key: "village", optional: false },
  { key: "crop", optional: false },
  { key: "symptoms", optional: false },
  { key: "duration", optional: true },
  { key: "affected_area", optional: true },
  { key: "assistance", optional: true },
  { key: "farmer_name", optional: true },
];

function getPromptText(key, lang) {
  const isTamil = lang === "tamil" || lang === "mixed_tamil";
  const isTanglish = lang === "tanglish";

  const map = {
    district: isTamil
      ? "நீங்கள் எந்த மாவட்டத்தில் விவசாயம் செய்கிறீர்கள்?"
      : isTanglish
      ? "Neenga endha district la vivasayam pannuringa?"
      : "Which district are you farming in?",
    village: isTamil
      ? "உங்கள் கிராமத்தின் பெயர் என்ன?"
      : isTanglish
      ? "Unga village name enna?"
      : "What is the name of your village?",
    crop: isTamil
      ? "எந்த பயிர் பாதிக்கப்பட்டுள்ளது?"
      : isTanglish
      ? "Endha crop affect aagirukku?"
      : "Which crop is affected?",
    symptoms: isTamil
      ? "என்ன மாதிரியான அறிகுறிகள் காணப்படுகின்றன?"
      : isTanglish
      ? "Enna symptoms kaanappaduthu?"
      : "What symptoms are you observing?",
    duration: isTamil
      ? 'இந்த பிரச்சனை எவ்வளவு காலமாக உள்ளது? (தவிர்க்க "skip" எனத் தட்டச்சு செய்யவும்)'
      : isTanglish
      ? 'Indha problem evlo naal-ah irukku? (Skip panna "skip" nu type pannunga)'
      : 'How long have you noticed this issue? (Type "skip" if unsure, or "done" to prepare the email now.)',
    affected_area: isTamil
      ? 'எவ்வளவு ஏக்கர் / எத்தனை விவசாயிகள் பாதிக்கப்பட்டுள்ளனர்? (தவிர்க்க "skip")'
      : isTanglish
      ? 'Evlo acres / eththanai farmers affect aagிருக்கanga? (Skip panna "skip")'
      : 'How much farmland or how many farmers are affected? (Optional — type "skip" or "done".)',
    assistance: isTamil
      ? 'வேளாண்மைத் துறையிடமிருந்து என்ன உதவி எதிர்பார்க்கிறீர்கள்? (தவிர்க்க "skip")'
      : isTanglish
      ? 'Agriculture department kitta irundhu enna help venum? (Skip panna "skip")'
      : 'What assistance are you requesting from the department? (Optional — type "skip" or "done".)',
    farmer_name: isTamil
      ? 'உங்கள் பெயரை மின்னஞ்சலில் சேர்க்க வேண்டுமா? (தவிர்க்க "skip")'
      : isTanglish
      ? 'Unga name email la add pannanuma? (Skip panna "skip")'
      : 'Would you like to include your name in the email? (Optional — type "skip" to stay anonymous.)',
    recipient_ask: isTamil
      ? "தயவுசெய்து பெறுநரின் (எ.கா. விவசாய அதிகாரி) மின்னஞ்சல் முகவரியை உள்ளிடவும். (ரத்து செய்ய \"cancel\")"
      : isTanglish
      ? "Please recipient email address (example: officer@gmail.com) enter pannunga. (Cancel panna \"cancel\")"
      : 'Please enter the recipient email address (for example, officer@tn.gov.in or example@gmail.com). Type "cancel" to exit.',
    recipient_invalid: isTamil
      ? "இது சரியான மின்னஞ்சல் முகவரி அல்ல. தயவுசெய்து சரியான மின்னஞ்சல் முகவரியை உள்ளிடவும்."
      : 'Please enter a valid recipient email address (for example, example@gmail.com), or type "cancel" to exit.',
  };

  return map[key] || map.recipient_ask;
}

function getNextDiscussionStep(details) {
  for (const step of DISCUSSION_STEPS) {
    if (!(step.key in details)) {
      return step;
    }
  }
  return null;
}

function isValidEmailAddress(value) {
  if (!value || typeof value !== "string") return false;
  if (value.includes("\r") || value.includes("\n")) return false;
  const parts = value
    .split(/[,;]/)
    .map((p) => p.trim())
    .filter(Boolean);
  if (parts.length === 0) return false;
  return parts.every((part) => EMAIL_ADDRESS_REGEX.test(part));
}

function extractValidRecipients(text) {
  const matches = text.match(new RegExp(INLINE_EMAIL_REGEX.source, "g")) || [];
  const unique = [];
  const seen = new Set();
  for (const m of matches) {
    const clean = m.trim();
    const low = clean.toLowerCase();
    if (EMAIL_ADDRESS_REGEX.test(clean) && !seen.has(low)) {
      seen.add(low);
      unique.push(clean);
    }
  }
  return unique.join(", ");
}

function detectEmailSendIntentLocal(text) {
  const trimmed = text.trim();
  const explicitCommand =
    /^(?:please\s+)?(?:send|write|compose|draft|prepare)\s+(?:an?\s+)?(?:e-?mail|mail)(?:\s+to\b.*|\s*(?:please|for me)?[.!]*)$/i.test(
      trimmed
    ) ||
    /^(?:please\s+)?(?:e-?mail|mail)\s+(?:to\s+\S.*|[^\s@]+@[^\s@]+\.[^\s@]+.*)$/i.test(
      trimmed
    );

  if (!explicitCommand) return null;

  const match = trimmed.match(INLINE_EMAIL_REGEX);
  const candidate = match ? match[0].trim() : "";

  return {
    is_email_intent: true,
    mode: "simple_send",
    language: "english",
    recipient_email: candidate && isValidEmailAddress(candidate) ? candidate : null,
    invalid_recipient: !candidate && /\bto\s+\S+/i.test(trimmed),
    recipient_role: null,
    detected_crop: null,
  };
}

// ─────────────────────────────────────────────────────────────────────────────
// App Component
// ─────────────────────────────────────────────────────────────────────────────

export default function App() {
  // Auth
  const [user, setUser] = useState(null);
  const [authLoading, setAuthLoading] = useState(true);
  const [centralEmailHealth, setCentralEmailHealth] = useState(null);
  const [centralGmailLoading, setCentralGmailLoading] = useState(false);
  const [centralGmailNotice, setCentralGmailNotice] = useState(null);
  const [emailDraftFlow, setEmailDraftFlow] = useState(null);
  const sendingDraftsRef = useRef(new Set());
  const cancellingDraftsRef = useRef(new Set());

  // Conversations
  const [conversations, setConversations] = useState([]);
  const [activeConversationId, setActiveConversationId] = useState(null);
  
  // Track if initial history load is complete
  const [historyLoaded, setHistoryLoaded] = useState(false);

  // UI state
  const [sidebarOpen, setSidebarOpen] = useState(window.innerWidth > 768);
  const [language, setLanguage] = useState("en");
  const [isSending, setIsSending] = useState(false);
  const [chatError, setChatError] = useState(null);

  // Backend
  const [backendStatus, setBackendStatus] = useState("checking");

  // ── Handle Central Gmail OAuth Callback Query Params ────────────────────
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const statusParam = params.get("central_gmail");
    if (!statusParam) return;

    if (statusParam === "connected") {
      const email = params.get("email") || "dhanuanbu0724@gmail.com";
      setCentralGmailNotice({
        type: "success",
        text: `Central Gmail (${email}) authorized successfully.`,
      });
    } else if (statusParam === "mismatch") {
      const expected = params.get("expected") || "dhanuanbu0724@gmail.com";
      const got = params.get("got") || "another account";
      setCentralGmailNotice({
        type: "error",
        text: `Authorization rejected: only ${expected} can be connected (signed in as ${got}).`,
      });
    } else if (statusParam === "error") {
      setCentralGmailNotice({
        type: "error",
        text: params.get("reason") || "Central Gmail authorization failed.",
      });
    }

    params.delete("central_gmail");
    params.delete("email");
    params.delete("expected");
    params.delete("got");
    params.delete("reason");
    const cleanQuery = params.toString();
    const cleanUrl = `${window.location.pathname}${cleanQuery ? `?${cleanQuery}` : ""}${window.location.hash}`;
    window.history.replaceState({}, document.title, cleanUrl);
  }, []);

  // ── Firebase Auth Listener ────────────────────────────────────────────────
  useEffect(() => {
    const unsubscribe = onAuthStateChanged(auth, async (currentUser) => {
      setHistoryLoaded(false);
      setUser(currentUser);

      if (currentUser) {
        try {
          const idToken = await currentUser.getIdToken();
          const [history, emailHealth] = await Promise.all([
            getHistory(idToken),
            getEmailHealth(idToken).catch(() => null),
          ]);

          if (Array.isArray(history) && history.length > 0) {
            setConversations(history);
            setActiveConversationId(history[0].id);
          } else {
            const newConv = createNewConversation();
            setConversations([newConv]);
            setActiveConversationId(newConv.id);
          }
          if (emailHealth) {
            setCentralEmailHealth(emailHealth);
          }
          setHistoryLoaded(true);
        } catch (err) {
          console.error("[AgriGuide] Failed to load history from backend:", err);
          const newConv = createNewConversation();
          setConversations([newConv]);
          setActiveConversationId(newConv.id);
          // Keep historyLoaded false if backend fetch failed so we don't overwrite DB with blank state
          setHistoryLoaded(false);
        }
      } else {
        // Clear all user-scoped state on logout
        setConversations([]);
        setActiveConversationId(null);
        setHistoryLoaded(false);
        setCentralEmailHealth(null);
        setCentralGmailNotice(null);
        setEmailDraftFlow(null);
        sendingDraftsRef.current.clear();
        cancellingDraftsRef.current.clear();
      }

      setAuthLoading(false);
    });
    return unsubscribe;
  }, []);

  // ── Backend Health Check ──────────────────────────────────────────────────
  useEffect(() => {
    let mounted = true;
    const check = async () => {
      try {
        await checkHealth();
        if (mounted) setBackendStatus("online");
      } catch {
        if (mounted) setBackendStatus("offline");
      }
    };
    check();
    const interval = setInterval(check, 30000);
    return () => {
      mounted = false;
      clearInterval(interval);
    };
  }, []);

  // ── Responsive Sidebar ────────────────────────────────────────────────────
  useEffect(() => {
    const handleResize = () => {
      if (window.innerWidth <= 768) {
        setSidebarOpen(false);
      }
    };
    window.addEventListener("resize", handleResize);
    return () => window.removeEventListener("resize", handleResize);
  }, []);

  // ── Active Conversation ───────────────────────────────────────────────────
  const activeConversation = useMemo(
    () => conversations.find((c) => c.id === activeConversationId) || null,
    [conversations, activeConversationId]
  );

  // ── New Conversation ──────────────────────────────────────────────────────
  const handleNewConversation = () => {
    const newConv = createNewConversation();
    setConversations((prev) => [newConv, ...prev]);
    setActiveConversationId(newConv.id);
    setChatError(null);
  };

  // ── Select Conversation ───────────────────────────────────────────────────
  const handleSelectConversation = (id) => {
    setActiveConversationId(id);
    setChatError(null);
  };

  // ── Delete Conversation ───────────────────────────────────────────────────
  const handleDeleteConversation = async (event, conversationId) => {
    if (event) event.stopPropagation();

    const remaining = conversations.filter((c) => c.id !== conversationId);
    let nextActiveId = activeConversationId;
    if (conversationId === activeConversationId) {
      nextActiveId = remaining.length > 0 ? remaining[0].id : null;
    }
    if (remaining.length === 0) {
      const fresh = createNewConversation();
      setConversations([fresh]);
      setActiveConversationId(fresh.id);
    } else {
      setConversations(remaining);
      setActiveConversationId(nextActiveId);
    }

    if (user) {
      try {
        const idToken = await user.getIdToken();
        await deleteConversation(conversationId, idToken);
      } catch (err) {
        console.error("[AgriGuide] Failed to delete conversation on server:", err);
      }
    }
  };

  // ── Admin Central Gmail OAuth Trigger ─────────────────────────────────────
  const handleConnectCentralGmail = async () => {
    if (!user || centralGmailLoading) return;
    setCentralGmailLoading(true);
    setCentralGmailNotice(null);

    try {
      const idToken = await user.getIdToken();
      const data = await getCentralGmailAuthUrl(idToken);
      if (!data?.authorization_url) {
        throw new Error("Backend did not return a Google authorization URL.");
      }
      window.location.href = data.authorization_url;
    } catch (error) {
      console.error("[AgriGuide] Central Gmail authorization failed:", error);
      setCentralGmailNotice({
        type: "error",
        text: error?.message || "Failed to start central Gmail authorization.",
      });
      setCentralGmailLoading(false);
    }
  };

  // ── Email Composition Helpers ─────────────────────────────────────────────
  const appendMessageToConversation = (conversationId, message, titleIfFirst = null) => {
    setConversations((prev) =>
      prev.map((conv) => {
        if (conv.id !== conversationId) return conv;
        const isFirst = conv.messages.length === 0;
        return {
          ...conv,
          title: isFirst && titleIfFirst ? getTitle(titleIfFirst) : conv.title,
          messages: [...conv.messages, message],
          updatedAt: Date.now(),
        };
      })
    );
  };

  const updateEmailPreviewStatus = (draftId, updates) => {
    setConversations((prev) =>
      prev.map((conv) => {
        const hasTarget = conv.messages.some(
          (msg) => msg.emailPreview?.draftId === draftId
        );
        if (!hasTarget) return conv;
        return {
          ...conv,
          messages: conv.messages.map((msg) =>
            msg.emailPreview?.draftId === draftId
              ? {
                  ...msg,
                  emailPreview: {
                    ...msg.emailPreview,
                    ...updates,
                  },
                }
              : msg
          ),
          updatedAt: Date.now(),
        };
      })
    );
  };

  const findConversationIdByDraftId = (draftId) => {
    const found = conversations.find((conv) =>
      conv.messages.some((msg) => msg.emailPreview?.draftId === draftId)
    );
    return found?.id || activeConversationId;
  };

  const handleConfirmSendEmail = async (draftId) => {
    if (!user || !draftId) return;
    if (sendingDraftsRef.current.has(draftId) || cancellingDraftsRef.current.has(draftId)) {
      return;
    }

    const targetConvId = findConversationIdByDraftId(draftId);
    sendingDraftsRef.current.add(draftId);
    updateEmailPreviewStatus(draftId, { status: "sending", error: null });
    setEmailDraftFlow((prev) =>
      prev && prev.draftId === draftId ? { ...prev, step: "sending" } : prev
    );

    try {
      const idToken = await user.getIdToken();
      const result = await sendEmailDraft(idToken, draftId);

      updateEmailPreviewStatus(draftId, { status: "sent", error: null });
      setEmailDraftFlow((prev) => (prev && prev.draftId === draftId ? null : prev));

      if (targetConvId) {
        const msgIdNote = result?.message_id ? ` (Message ID: ${result.message_id})` : "";
        appendMessageToConversation(targetConvId, {
          id: crypto.randomUUID(),
          role: "assistant",
          content: `Email sent successfully!${msgIdNote}`,
          timestamp: Date.now(),
        });
      }
    } catch (error) {
      console.error("[AgriGuide] Failed to send email draft:", error);
      const errMsg = error?.message || "Failed to send email. Please try again.";

      updateEmailPreviewStatus(draftId, { status: "failed", error: errMsg });
      setEmailDraftFlow((prev) => (prev && prev.draftId === draftId ? null : prev));

      if (targetConvId) {
        appendMessageToConversation(targetConvId, {
          id: crypto.randomUUID(),
          role: "assistant",
          isError: true,
          content: `Sending failed: ${errMsg}`,
          timestamp: Date.now(),
        });
      }
    } finally {
      sendingDraftsRef.current.delete(draftId);
    }
  };

  const handleCancelEmailDraft = async (draftId) => {
    if (!draftId) {
      setEmailDraftFlow(null);
      return;
    }
    if (sendingDraftsRef.current.has(draftId) || cancellingDraftsRef.current.has(draftId)) {
      return;
    }

    const targetConvId = findConversationIdByDraftId(draftId);
    cancellingDraftsRef.current.add(draftId);

    try {
      if (user) {
        const idToken = await user.getIdToken();
        try {
          await cancelEmailDraft(idToken, draftId);
        } catch (err) {
          // Draft may already be expired or consumed; still close the preview safely.
          console.warn("[AgriGuide] Draft cancellation notice:", err?.message || err);
        }
      }

      updateEmailPreviewStatus(draftId, { status: "cancelled", error: null });
      setEmailDraftFlow((prev) => (prev && prev.draftId === draftId ? null : prev));

      if (targetConvId) {
        appendMessageToConversation(targetConvId, {
          id: crypto.randomUUID(),
          role: "assistant",
          content: "Email draft cancelled.",
          timestamp: Date.now(),
        });
      }
    } finally {
      cancellingDraftsRef.current.delete(draftId);
    }
  };

  const handleEditEmailDraft = async (draftId, updatedEmail) => {
    if (!user || !draftId) {
      throw new Error("Please sign in again to edit this draft.");
    }
    const idToken = await user.getIdToken();
    const data = await updateEmailDraft(idToken, draftId, updatedEmail);
    const saved = data?.email || updatedEmail;

    updateEmailPreviewStatus(draftId, {
      to: saved.to,
      subject: saved.subject,
      body: saved.body,
      error: null,
    });

    setEmailDraftFlow((prev) =>
      prev && prev.draftId === draftId
        ? { ...prev, to: saved.to, subject: saved.subject, body: saved.body }
        : prev
    );
  };

  const createAndShowDraftPreview = async (
    conversationId,
    emailPayload,
    { sources = [], language: draftLang = "english", mode = "simple_send" } = {}
  ) => {
    setIsSending(true);
    try {
      const idToken = await user.getIdToken();
      const data = await createEmailDraft(idToken, emailPayload);

      const draftId = data?.draft_id;
      if (!draftId) {
        throw new Error("Server did not return a draft ID.");
      }

      const previewEmail = data?.email || emailPayload;
      const senderEmail = data?.sender_email || "";

      setEmailDraftFlow({
        conversationId,
        step: "preview",
        mode,
        language: draftLang,
        to: previewEmail.to,
        subject: previewEmail.subject,
        body: previewEmail.body,
        draftId,
        sources,
      });

      appendMessageToConversation(conversationId, {
        id: crypto.randomUUID(),
        role: "assistant",
        content:
          draftLang === "tamil" || draftLang === "mixed_tamil"
            ? "அனுப்புவதற்கு முன் உங்கள் மின்னஞ்சலைச் சரிபார்க்கவும் (தேவையானால் Edit செய்யலாம்):"
            : "Please review your email below before sending (you can also edit it before confirming):",
        emailPreview: {
          draftId,
          senderEmail,
          to: previewEmail.to,
          subject: previewEmail.subject,
          body: previewEmail.body,
          sources,
          status: "pending",
          error: null,
        },
        timestamp: Date.now(),
      });
    } catch (error) {
      console.error("[AgriGuide] Failed to create email draft:", error);
      const errMsg = error?.message || "Unable to create email draft.";
      setEmailDraftFlow(null);
      appendMessageToConversation(conversationId, {
        id: crypto.randomUUID(),
        role: "assistant",
        isError: true,
        content: `Could not create email draft: ${errMsg}`,
        timestamp: Date.now(),
      });
    } finally {
      setIsSending(false);
    }
  };

  const generateWithAssistantAndContinue = async (
    conversationId,
    { prompt, language: draftLang, mode, recipientRole, recipientEmail, details }
  ) => {
    setIsSending(true);
    setEmailDraftFlow({
      conversationId,
      step: "creating",
      mode,
      language: draftLang,
      recipientRole: recipientRole || null,
      details: details || {},
      to: recipientEmail || "",
      subject: "",
      body: "",
      draftId: null,
    });

    try {
      const idToken = await user.getIdToken();
      const generated = await generateEmailDraft(idToken, {
        prompt,
        language: draftLang,
        mode,
        recipient_role: recipientRole || null,
        details: details || {},
      });

      const subject = generated?.subject || "Agricultural Assistance Request";
      const body = generated?.body || "";
      const sources = Array.isArray(generated?.sources) ? generated.sources : [];

      if (recipientEmail && isValidEmailAddress(recipientEmail)) {
        setIsSending(false);
        await createAndShowDraftPreview(
          conversationId,
          { to: recipientEmail, subject, body },
          { sources, language: draftLang, mode }
        );
        return;
      }

      // Ask ONLY for the missing recipient email address
      setEmailDraftFlow({
        conversationId,
        step: "recipient_after_generate",
        mode,
        language: draftLang,
        recipientRole: recipientRole || null,
        details: details || {},
        to: "",
        subject,
        body,
        sources,
        draftId: null,
      });

      const roleHint = recipientRole ? ` (${recipientRole})` : "";
      appendMessageToConversation(conversationId, {
        id: crypto.randomUUID(),
        role: "assistant",
        content:
          draftLang === "tamil" || draftLang === "mixed_tamil"
            ? `உங்கள் மின்னஞ்சல் தயாராகிவிட்டது!\n\nதயவுசெய்து பெறுநரின்${roleHint} மின்னஞ்சல் முகவரியை உள்ளிடவும் (ரத்து செய்ய "cancel").`
            : `I have prepared your email draft with recommendations.\n\nPlease enter the recipient's email address${roleHint} so I can show you the preview. (Type "cancel" to exit.)`,
        timestamp: Date.now(),
      });
    } catch (error) {
      console.error("[AgriGuide] Email generation failed:", error);
      setEmailDraftFlow(null);
      appendMessageToConversation(conversationId, {
        id: crypto.randomUUID(),
        role: "assistant",
        isError: true,
        content: `Could not generate email draft: ${error?.message || "Please try again."}`,
        timestamp: Date.now(),
      });
    } finally {
      setIsSending(false);
    }
  };

  const handleSendMessage = async (question) => {
    if (!question?.trim() || isSending) return;
    if (!user) return;

    setChatError(null);
    const trimmedQuestion = question.trim();

    // Ensure an active conversation exists
    let conversationId = activeConversationId;
    if (!conversationId) {
      const newConv = createNewConversation();
      conversationId = newConv.id;
      setConversations((prev) => [newConv, ...prev]);
      setActiveConversationId(conversationId);
    }

    const userMessageId = crypto.randomUUID();
    const userMessage = {
      id: userMessageId,
      role: "user",
      content: trimmedQuestion,
      timestamp: Date.now(),
    };

    // Immediately show user message
    appendMessageToConversation(conversationId, userMessage, trimmedQuestion);

    const activeFlow =
      emailDraftFlow && emailDraftFlow.conversationId === conversationId
        ? emailDraftFlow
        : null;

    // ── Handle active multi-step Gmail composition flow ────────────────────
    if (activeFlow) {
      if (activeFlow.step === "creating" || activeFlow.step === "sending") {
        appendMessageToConversation(conversationId, {
          id: crypto.randomUUID(),
          role: "assistant",
          content:
            activeFlow.step === "sending"
              ? "Your email is currently being sent. Please wait a moment."
              : "Preparing your email draft preview. Please wait a moment.",
          timestamp: Date.now(),
        });
        return;
      }

      if (EMAIL_CANCEL_REGEX.test(trimmedQuestion)) {
        if (activeFlow.draftId) {
          await handleCancelEmailDraft(activeFlow.draftId);
        } else {
          setEmailDraftFlow(null);
          appendMessageToConversation(conversationId, {
            id: crypto.randomUUID(),
            role: "assistant",
            content:
              activeFlow.language === "tamil" || activeFlow.language === "mixed_tamil"
                ? "மின்னஞ்சல் உருவாக்கம் ரத்து செய்யப்பட்டது."
                : "Email composition cancelled.",
            timestamp: Date.now(),
          });
        }
        return;
      }

      // Discussion mode: collect one detail at a time
      if (activeFlow.step === "discussion") {
        const currentField = activeFlow.currentField;
        const updatedDetails = { ...(activeFlow.details || {}) };

        if (READY_REGEX.test(trimmedQuestion)) {
          await generateWithAssistantAndContinue(conversationId, {
            prompt: activeFlow.initialPrompt,
            language: activeFlow.language,
            mode: "discussion",
            recipientRole: activeFlow.recipientRole,
            recipientEmail: activeFlow.to || null,
            details: updatedDetails,
          });
          return;
        }

        const isSkip = SKIP_REGEX.test(trimmedQuestion);
        updatedDetails[currentField] = isSkip ? "" : trimmedQuestion;

        const nextStep = getNextDiscussionStep(updatedDetails);
        if (nextStep) {
          setEmailDraftFlow({
            ...activeFlow,
            details: updatedDetails,
            currentField: nextStep.key,
          });
          appendMessageToConversation(conversationId, {
            id: crypto.randomUUID(),
            role: "assistant",
            content: getPromptText(nextStep.key, activeFlow.language),
            timestamp: Date.now(),
          });
          return;
        }

        await generateWithAssistantAndContinue(conversationId, {
          prompt: activeFlow.initialPrompt,
          language: activeFlow.language,
          mode: "discussion",
          recipientRole: activeFlow.recipientRole,
          recipientEmail: activeFlow.to || null,
          details: updatedDetails,
        });
        return;
      }

      // Recipient entered AFTER Gemini already generated subject & body
      if (activeFlow.step === "recipient_after_generate") {
        const extracted = extractValidRecipients(trimmedQuestion);
        const candidate = extracted || trimmedQuestion;

        if (!isValidEmailAddress(candidate)) {
          appendMessageToConversation(conversationId, {
            id: crypto.randomUUID(),
            role: "assistant",
            content: getPromptText("recipient_invalid", activeFlow.language),
            timestamp: Date.now(),
          });
          return;
        }

        await createAndShowDraftPreview(
          conversationId,
          { to: candidate, subject: activeFlow.subject, body: activeFlow.body },
          {
            sources: activeFlow.sources || [],
            language: activeFlow.language,
            mode: activeFlow.mode || "direct_recommendation",
          }
        );
        return;
      }

      // Simple send mode: collect recipient -> subject -> body
      if (activeFlow.step === "recipient") {
        const extracted = extractValidRecipients(trimmedQuestion);
        const candidate = extracted || trimmedQuestion;

        if (!isValidEmailAddress(candidate)) {
          appendMessageToConversation(conversationId, {
            id: crypto.randomUUID(),
            role: "assistant",
            content: getPromptText("recipient_invalid", activeFlow.language),
            timestamp: Date.now(),
          });
          return;
        }

        setEmailDraftFlow({
          ...activeFlow,
          step: "subject",
          to: candidate,
        });
        appendMessageToConversation(conversationId, {
          id: crypto.randomUUID(),
          role: "assistant",
          content: "What is the email subject?",
          timestamp: Date.now(),
        });
        return;
      }

      if (activeFlow.step === "subject") {
        const cleanSubject = trimmedQuestion.replace(/[\r\n]+/g, " ").trim();
        if (!cleanSubject) {
          appendMessageToConversation(conversationId, {
            id: crypto.randomUUID(),
            role: "assistant",
            content:
              'The subject cannot be empty. What is the email subject? (Type "cancel" to exit.)',
            timestamp: Date.now(),
          });
          return;
        }

        setEmailDraftFlow({
          ...activeFlow,
          step: "body",
          subject: cleanSubject,
        });
        appendMessageToConversation(conversationId, {
          id: crypto.randomUUID(),
          role: "assistant",
          content: "What should I write in the email?",
          timestamp: Date.now(),
        });
        return;
      }

      if (activeFlow.step === "body") {
        await createAndShowDraftPreview(
          conversationId,
          { to: activeFlow.to, subject: activeFlow.subject, body: trimmedQuestion },
          { sources: [], language: activeFlow.language || "english", mode: "simple_send" }
        );
        return;
      }

      if (activeFlow.step === "preview") {
        appendMessageToConversation(conversationId, {
          id: crypto.randomUUID(),
          role: "assistant",
          content:
            'Your email preview is ready above. Please click **Confirm & Send** to send it, **Edit** to make changes, or **Cancel** (or type "cancel") to discard it.',
          timestamp: Date.now(),
        });
        return;
      }
    }

    // ── Detect new multilingual email intent (Tamil / English / Tanglish) ──
    let emailIntent = null;
    try {
      const idToken = await user.getIdToken();
      emailIntent = await analyzeEmailIntent(idToken, trimmedQuestion);
    } catch {
      emailIntent = detectEmailSendIntentLocal(trimmedQuestion);
    }

    if (emailIntent?.is_email_intent) {
      const intentLang = emailIntent.language || "english";
      const intentMode = emailIntent.mode || "simple_send";

      if (intentMode === "direct_recommendation") {
        await generateWithAssistantAndContinue(conversationId, {
          prompt: trimmedQuestion,
          language: intentLang,
          mode: "direct_recommendation",
          recipientRole: emailIntent.recipient_role,
          recipientEmail: emailIntent.recipient_email,
          details: emailIntent.detected_crop ? { crop: emailIntent.detected_crop } : {},
        });
        return;
      }

      if (intentMode === "discussion") {
        const prefilled = {};
        if (emailIntent.detected_crop) {
          prefilled.crop = emailIntent.detected_crop;
        }
        const firstStep = getNextDiscussionStep(prefilled) || DISCUSSION_STEPS[0];

        setEmailDraftFlow({
          conversationId,
          step: "discussion",
          mode: "discussion",
          language: intentLang,
          initialPrompt: trimmedQuestion,
          recipientRole: emailIntent.recipient_role || null,
          to: emailIntent.recipient_email || "",
          details: prefilled,
          currentField: firstStep.key,
          subject: "",
          body: "",
          draftId: null,
        });

        appendMessageToConversation(conversationId, {
          id: crypto.randomUUID(),
          role: "assistant",
          content: getPromptText(firstStep.key, intentLang),
          timestamp: Date.now(),
        });
        return;
      }

      // Simple send mode
      if (emailIntent.recipient_email) {
        setEmailDraftFlow({
          conversationId,
          step: "subject",
          mode: "simple_send",
          language: intentLang,
          to: emailIntent.recipient_email,
          subject: "",
          body: "",
          draftId: null,
        });
        appendMessageToConversation(conversationId, {
          id: crypto.randomUUID(),
          role: "assistant",
          content: "What is the email subject?",
          timestamp: Date.now(),
        });
      } else {
        setEmailDraftFlow({
          conversationId,
          step: "recipient",
          mode: "simple_send",
          language: intentLang,
          to: "",
          subject: "",
          body: "",
          draftId: null,
        });
        appendMessageToConversation(conversationId, {
          id: crypto.randomUUID(),
          role: "assistant",
          content: getPromptText(
            emailIntent.invalid_recipient ? "recipient_invalid" : "recipient_ask",
            intentLang
          ),
          timestamp: Date.now(),
        });
      }
      return;
    }

    // ── Standard Agricultural RAG Chat Flow ────────────────────────────────
    setIsSending(true);

    try {
      const idToken = await user.getIdToken();
      const response = await sendChatMessage(
        trimmedQuestion,
        conversationId,
        idToken,
        userMessageId
      );

      const serverConv = response?.conversation;
      const assistantMessage = {
        id: serverConv?.messages?.slice(-1)[0]?.id || crypto.randomUUID(),
        role: "assistant",
        content:
          response?.answer ||
          "I couldn't generate a response. Please try again.",
        timestamp: Date.now(),
      };

      setConversations((prev) =>
        prev.map((conv) => {
          if (conv.id !== conversationId) return conv;
          return {
            ...conv,
            title: serverConv?.title || conv.title,
            messages: [...conv.messages, assistantMessage],
            updatedAt: Date.now(),
          };
        })
      );
    } catch (error) {
      console.error("[AgriGuide] Send message failed:", error);

      const errorMessage = {
        id: crypto.randomUUID(),
        role: "assistant",
        isError: true,
        content:
          error?.message ||
          "Something went wrong connecting to AgriGuide AI. Please check the backend and try again.",
        timestamp: Date.now(),
      };

      setConversations((prev) =>
        prev.map((conv) => {
          if (conv.id !== conversationId) return conv;
          return {
            ...conv,
            messages: [...conv.messages, errorMessage],
            updatedAt: Date.now(),
          };
        })
      );

      setChatError(
        error?.message || "Failed to contact AgriGuide AI. Is the backend running?"
      );
    } finally {
      setIsSending(false);
    }
  };

  // ── Logout ────────────────────────────────────────────────────────────────
  const handleLogout = async () => {
    try {
      await signOut(auth);
    } catch (error) {
      console.error("[AgriGuide] Logout failed:", error);
    }
  };

  // ─────────────────────────────────────────────────────────────────────────
  // RENDER: Auth Loading
  // ─────────────────────────────────────────────────────────────────────────

  if (authLoading) {
    return (
      <div className="app-auth-loading">
        <div className="auth-loading-card">
          <div className="loading-leaf-icon">
            <Leaf size={32} />
          </div>
          <h2 className="loading-brand-name">AgriGuide</h2>
          <p className="loading-text">Preparing your farming assistant...</p>
          <div className="loading-spinner-bar" />
        </div>
      </div>
    );
  }

  // ─────────────────────────────────────────────────────────────────────────
  // RENDER: Not Logged In → Show Auth
  // ─────────────────────────────────────────────────────────────────────────

  if (!user) {
    return <Auth onLogin={setUser} />;
  }

  // ─────────────────────────────────────────────────────────────────────────
  // RENDER: Main Application
  // ─────────────────────────────────────────────────────────────────────────

  return (
    <div className="agriguide-app-shell">
      {/* ── Sidebar ─────────────────────────────────────────────────── */}
      <Sidebar
        isOpen={sidebarOpen}
        onClose={() => setSidebarOpen(false)}
        onNewChat={handleNewConversation}
        conversations={conversations}
        activeConversationId={activeConversationId}
        onSelectConversation={handleSelectConversation}
        onDeleteConversation={handleDeleteConversation}
        user={user}
        onLogout={handleLogout}
      />

      {/* ── Main Content Area ────────────────────────────────────────── */}
      <div className="agriguide-main-area">
        {/* Header */}
        <Header
          onToggleSidebar={() => setSidebarOpen((prev) => !prev)}
          backendStatus={backendStatus}
          language={language}
          onLanguageChange={setLanguage}
        />
        {/* Admin-Only Central Gmail Authorization Bar */}
        {centralEmailHealth?.is_admin && (
          <div className="gmail-panel">
            <div className="gmail-panel-top">
              <div className="gmail-account-info">
                <div className="gmail-account-line">
                  <span className="gmail-account-label">Central Gmail Sender:</span>
                  <span className="gmail-account-email">
                    {centralEmailHealth.sender_email || "dhanuanbu0724@gmail.com"}
                  </span>
                  <span
                    className={`gmail-status-pill ${
                      centralEmailHealth.configured ? "connected" : "disconnected"
                    }`}
                  >
                    {centralEmailHealth.configured ? "Authorized" : "Authorization Required"}
                  </span>
                </div>
              </div>
              <div className="gmail-panel-actions">
                <button
                  type="button"
                  onClick={handleConnectCentralGmail}
                  disabled={centralGmailLoading}
                  className="gmail-action-btn gmail-btn-connect"
                >
                  {centralGmailLoading
                    ? "Redirecting..."
                    : centralEmailHealth.configured
                    ? "Reconnect Central Gmail"
                    : "Connect Central Gmail"}
                </button>
              </div>
            </div>

            {centralGmailNotice && (
              <div className={`gmail-notice ${centralGmailNotice.type}`} role="status">
                <span>{centralGmailNotice.text}</span>
                <button
                  type="button"
                  className="gmail-notice-close"
                  onClick={() => setCentralGmailNotice(null)}
                  aria-label="Dismiss notice"
                >
                  ×
                </button>
              </div>
            )}
          </div>
        )}

        {/* Chat Window (messages or welcome) */}
        <div className="agriguide-chat-section">
          <ChatWindow
            messages={activeConversation?.messages || []}
            isLoading={isSending}
            error={chatError}
            language={language}
            onSendMessage={handleSendMessage}
            onClearError={() => setChatError(null)}
            onConfirmEmail={handleConfirmSendEmail}
            onCancelEmail={handleCancelEmailDraft}
            onEditEmail={handleEditEmailDraft}
          />
        </div>

        {/* Fixed Chat Input Area */}
        <div className="agriguide-input-area">
          <ChatInput
            onSendMessage={handleSendMessage}
            disabled={isSending || backendStatus === "offline"}
            language={language}
          />
          <p className="input-disclaimer">
            AgriGuide provides agricultural guidance based on your farming knowledge base. Always consult local agriculture experts for critical decisions.
          </p>
        </div>
      </div>
    </div>
  );
}