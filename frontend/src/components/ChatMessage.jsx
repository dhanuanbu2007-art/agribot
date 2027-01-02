import React, { useMemo, useState, useEffect, useRef } from 'react';
import { Sprout, User, AlertTriangle, Volume2, VolumeX, X, Loader2, Mail, Send, CheckCircle2, XCircle, Pencil, Save } from 'lucide-react';
import Markdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import SourceCard from './SourceCard';
import { generateTamilTTS } from '../services/api';
import { auth } from '../firebase';

/**
 * Parses assistant response text to extract any trailing source section.
 * e.g., "*(Source: Fertilizer & Nutrient Management, pages 1, 2, 4, 8)*"
 */
function parseMessageContent(text) {
  if (!text) return { body: '', sources: null };

  const sourceRegex = /(?:(?:\r?\n)+)(?:[\*\_\(\[\{]{0,3}\s*(?:Sources?|References?|Source Note):?\s*)([\s\S]*)$/i;
  const match = text.match(sourceRegex);

  if (match && match.index !== undefined) {
    const body = text.substring(0, match.index).trim();
    let rawSources = match[1].trim();
    rawSources = rawSources.replace(/[\)\*\_\]\}\s]+$/, '').trim();
    if (body.length > 0 && rawSources.length > 0) {
      return { body, sources: rawSources };
    }
  }

  return { body: text, sources: null };
}

function formatTimestamp(timeValue) {
  if (!timeValue) return '';
  try {
    const date = new Date(timeValue);
    if (isNaN(date.getTime())) return '';
    return date.toLocaleTimeString([], {
      hour: '2-digit',
      minute: '2-digit',
    });
  } catch {
    return '';
  }
}

/**
 * Strips markdown markup to prepare clean text for text-to-speech
 * Preserves Tamil Unicode characters (\u0B80 - \u0BFF) and general punctuation
 */
function cleanTextForSpeech(text) {
  if (!text) return '';
  let clean = text;
  // Remove markdown source notes
  clean = clean.replace(/\*?\(?\s*(?:Sources?|References?|Source Note):?[\s\S]*?\)?\*?/gi, '');
  // Remove markdown links [text](url) -> text
  clean = clean.replace(/\[([^\]]+)\]\([^)]+\)/g, '$1');
  // Remove markdown formatting symbols like *, _, #, `, >, ~
  clean = clean.replace(/[\*\_#`>~]/g, '');
  // Remove list bullets / numbering at start of lines
  clean = clean.replace(/^(?:\s*[-+*]|\s*\d+\.)\s+/gm, '');
  return clean.trim();
}

/**
 * Find suitable voice from browser SpeechSynthesis
 */
function getBestVoice(voices, langCode) {
  if (!voices || voices.length === 0) return null;

  const targetLang = langCode.toLowerCase().replace('_', '-'); // e.g. "ta-in"
  const targetPrefix = targetLang.split('-')[0]; // e.g. "ta"

  // 1. Exact language match (e.g. ta-IN or ta_IN)
  let voice = voices.find((v) => v.lang && v.lang.toLowerCase().replace('_', '-') === targetLang);
  if (voice) return voice;

  // 2. Prefix language match (e.g. ta)
  voice = voices.find((v) => v.lang && v.lang.toLowerCase().startsWith(targetPrefix));
  if (voice) return voice;

  // 3. Name match (voice name contains "tamil" or "ta-in")
  voice = voices.find(
    (v) =>
      v.name &&
      (v.name.toLowerCase().includes('tamil') || v.name.toLowerCase().includes('ta-in'))
  );
  if (voice) return voice;

  return null;
}

export default function ChatMessage({ message, language = 'en', onConfirmEmail, onCancelEmail, onEditEmail }) {
  const isUser = message.role === 'user';
  const rawText = message.content || message.text || '';
  const isError = Boolean(message.isError);
  const emailPreview = message.emailPreview || null;

  const [isEditingEmail, setIsEditingEmail] = useState(false);
  const [editTo, setEditTo] = useState(emailPreview?.to || '');
  const [editSubject, setEditSubject] = useState(emailPreview?.subject || '');
  const [editBody, setEditBody] = useState(emailPreview?.body || '');
  const [editError, setEditError] = useState('');
  const [isSavingEdit, setIsSavingEdit] = useState(false);

  useEffect(() => {
    if (emailPreview && !isEditingEmail) {
      setEditTo(emailPreview.to || '');
      setEditSubject(emailPreview.subject || '');
      setEditBody(emailPreview.body || '');
    }
  }, [emailPreview?.to, emailPreview?.subject, emailPreview?.body, isEditingEmail]);

  const handleSaveEmailEdit = async () => {
    const cleanTo = editTo.trim();
    const cleanSubject = editSubject.replace(/[\r\n]+/g, ' ').trim();
    const cleanBody = editBody.trim();

    if (!cleanTo || !cleanSubject || !cleanBody) {
      setEditError('Recipient, subject, and message are all required.');
      return;
    }
    const recipientParts = cleanTo.split(/[,;]/).map((p) => p.trim()).filter(Boolean);
    if (
      recipientParts.length === 0 ||
      !recipientParts.every((p) => /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(p))
    ) {
      setEditError('Please enter valid recipient email address(es), separated by commas if multiple.');
      return;
    }
    if (!onEditEmail || !emailPreview?.draftId) {
      setEditError('Unable to update draft right now.');
      return;
    }

    setEditError('');
    setIsSavingEdit(true);
    try {
      await onEditEmail(emailPreview.draftId, {
        to: cleanTo,
        subject: cleanSubject,
        body: cleanBody,
      });
      setIsEditingEmail(false);
    } catch (err) {
      setEditError(err?.message || 'Failed to save changes.');
    } finally {
      setIsSavingEdit(false);
    }
  };

  const [isSpeaking, setIsSpeaking] = useState(false);
  const [isLoadingAudio, setIsLoadingAudio] = useState(false);
  const [voices, setVoices] = useState([]);
  const [ttsError, setTtsError] = useState(null);
  
  const utteranceRef = useRef(null);
  const audioObjRef = useRef(null);

  const { body, sources } = useMemo(() => {
    if (isUser) return { body: rawText, sources: null };
    return parseMessageContent(rawText);
  }, [isUser, rawText]);

  const time = formatTimestamp(message.timestamp);

  // Load browser voices asynchronously (handles onvoiceschanged event)
  useEffect(() => {
    if (typeof window === 'undefined' || !window.speechSynthesis) return;

    const updateVoices = () => {
      const avail = window.speechSynthesis.getVoices();
      if (avail && avail.length > 0) {
        setVoices(avail);
      }
    };

    updateVoices();

    if (window.speechSynthesis.onvoiceschanged !== undefined) {
      window.speechSynthesis.onvoiceschanged = updateVoices;
    }
  }, []);

  // Stop speech on unmount
  useEffect(() => {
    return () => {
      if (typeof window !== 'undefined' && window.speechSynthesis) {
        window.speechSynthesis.cancel();
      }
      if (audioObjRef.current) {
        audioObjRef.current.onerror = null;
        audioObjRef.current.onended = null;
        audioObjRef.current.onplay = null;
        audioObjRef.current.pause();
        const src = audioObjRef.current.src;
        audioObjRef.current.src = "";
        if (src && src.startsWith("blob:")) {
          URL.revokeObjectURL(src);
        }
        audioObjRef.current = null;
      }
    };
  }, []);

  const handleToggleSpeech = async () => {
    if (isSpeaking || isLoadingAudio) {
      if (typeof window !== 'undefined' && window.speechSynthesis) {
        window.speechSynthesis.cancel();
      }
      if (audioObjRef.current) {
        audioObjRef.current.onerror = null;
        audioObjRef.current.onended = null;
        audioObjRef.current.onplay = null;
        audioObjRef.current.pause();
        audioObjRef.current.currentTime = 0;
        const src = audioObjRef.current.src;
        audioObjRef.current.src = "";
        if (src && src.startsWith("blob:")) {
          URL.revokeObjectURL(src);
        }
        audioObjRef.current = null;
      }
      setIsSpeaking(false);
      setIsLoadingAudio(false);
      return;
    }

    if (typeof window !== 'undefined' && window.speechSynthesis) {
      window.speechSynthesis.cancel();
    }
    if (audioObjRef.current) {
      audioObjRef.current.onerror = null;
      audioObjRef.current.onended = null;
      audioObjRef.current.onplay = null;
      audioObjRef.current.pause();
      const oldSrc = audioObjRef.current.src;
      audioObjRef.current.src = "";
      if (oldSrc && oldSrc.startsWith("blob:")) {
        URL.revokeObjectURL(oldSrc);
      }
      audioObjRef.current = null;
    }
    
    setTtsError(null);

    const printableText = cleanTextForSpeech(body);
    if (!printableText) return;

    const hasTamil = /[\u0B80-\u0BFF]/.test(printableText);

    if (hasTamil) {
      // Use Cloud TTS for Tamil
      setIsLoadingAudio(true);
      try {
        let token = null;
        if (auth.currentUser) {
          token = await auth.currentUser.getIdToken();
        }
        
        const audioUrl = await generateTamilTTS(printableText, token);
        const audio = new Audio(audioUrl);
        audioObjRef.current = audio;
        
        audio.onplay = () => {
          setIsLoadingAudio(false);
          setIsSpeaking(true);
        };
        
        audio.onended = () => {
          setIsSpeaking(false);
          if (audioObjRef.current === audio) {
            audioObjRef.current = null;
          }
          URL.revokeObjectURL(audioUrl);
        };
        
        audio.onerror = (e) => {
          console.error("[Audio Playback Error Event]", e, audio.error);
          setIsLoadingAudio(false);
          setIsSpeaking(false);
          if (audioObjRef.current === audio) {
            audioObjRef.current = null;
          }
          const detail = audio.error?.message || (audio.error?.code ? `(error code ${audio.error.code})` : "");
          setTtsError(`Failed to play Tamil audio ${detail}`.trim());
          URL.revokeObjectURL(audioUrl);
        };
        
        try {
          await audio.play();
        } catch (playErr) {
          if (playErr.name !== 'AbortError') {
            console.error("[Audio Play Catch]", playErr);
            setIsLoadingAudio(false);
            setIsSpeaking(false);
            setTtsError(playErr.message || "Failed to start Tamil audio playback.");
          }
        }
        return;
      } catch (err) {
        console.error("[Cloud TTS Error]", err);
        setIsLoadingAudio(false);
        setIsSpeaking(false);

        // Fallback to browser SpeechSynthesis if a Tamil voice is available locally
        let currentVoices = voices;
        if (!currentVoices || currentVoices.length === 0) {
          currentVoices = (typeof window !== 'undefined' && window.speechSynthesis)
            ? window.speechSynthesis.getVoices() || []
            : [];
        }
        const tamilVoice = getBestVoice(currentVoices, 'ta-IN');
        if (tamilVoice && typeof window !== 'undefined' && window.speechSynthesis) {
          try {
            const utterance = new SpeechSynthesisUtterance(printableText);
            utterance.lang = 'ta-IN';
            utterance.voice = tamilVoice;
            utterance.onstart = () => setIsSpeaking(true);
            utterance.onend = () => {
              setIsSpeaking(false);
              utteranceRef.current = null;
            };
            utterance.onerror = (ev) => {
              setIsSpeaking(false);
              utteranceRef.current = null;
              if (ev.error !== 'interrupted' && ev.error !== 'canceled') {
                setTtsError("Browser Tamil speech playback failed.");
              }
            };
            utteranceRef.current = utterance;
            setIsSpeaking(true);
            window.speechSynthesis.speak(utterance);
            return;
          } catch (speechErr) {
            console.warn("[Browser TTS Fallback Error]", speechErr);
          }
        }

        const msg = err.message === "Not Found" || err.message?.includes("404")
          ? "Tamil speech service is temporarily updating on the backend. Please try again shortly."
          : (err.message || "Failed to generate Tamil speech via cloud.");
        setTtsError(msg);
      }
      return;
    }

    // Fallback to Browser TTS for English
    const langCode = 'en-IN';
    let currentVoices = voices;
    if (!currentVoices || currentVoices.length === 0) {
      currentVoices = window.speechSynthesis.getVoices() || [];
    }

    const selectedVoice = getBestVoice(currentVoices, langCode);
    const utterance = new SpeechSynthesisUtterance(printableText);
    utterance.lang = langCode;

    if (selectedVoice) {
      utterance.voice = selectedVoice;
    }

    utterance.onstart = () => setIsSpeaking(true);
    utterance.onend = () => {
      setIsSpeaking(false);
      utteranceRef.current = null;
    };
    utterance.onerror = (event) => {
      setIsSpeaking(false);
      utteranceRef.current = null;
      if (event.error === 'language-unavailable' || event.error === 'voice-unavailable') {
        setTtsError('English speech voice is unavailable in your browser.');
      } else if (event.error !== 'interrupted' && event.error !== 'canceled') {
        setTtsError('Failed to play audio answer. Please try again.');
      }
    };

    utteranceRef.current = utterance;
    setIsSpeaking(true);

    try {
      window.speechSynthesis.speak(utterance);
    } catch (err) {
      setIsSpeaking(false);
      setTtsError('Failed to start speech playback.');
    }
  };

  const isTtsSupported = true; // Since we now use Cloud API + Browser API

  return (
    <div className={`agriguide-msg-row ${isUser ? 'user-msg' : 'assistant-msg'} ${isError ? 'error-msg' : ''}`}>
      {/* Avatar */}
      <div className={`msg-avatar-box ${isUser ? 'user-avatar' : 'assistant-avatar'}`} aria-hidden="true">
        {isUser ? (
          <User size={16} />
        ) : isError ? (
          <AlertTriangle size={16} className="error-icon" />
        ) : (
          <Sprout size={16} strokeWidth={2.4} />
        )}
      </div>

      {/* Message Bubble Container */}
      <div className="msg-content-wrapper">
        <div className="msg-header-info">
          <span className="msg-sender-name">
            {isUser ? 'You' : 'AgriGuide'}
          </span>
          {!isUser && !isError && (
            <span className="msg-role-tag">Agriculture Advisory</span>
          )}
          {time && <span className="msg-timestamp">{time}</span>}

          {/* Text-to-Speech Speaker Button */}
          {!isUser && !isError && !emailPreview && isTtsSupported && body && (
            <button
              type="button"
              className={`msg-speaker-btn ${isSpeaking ? 'speaking' : ''} ${isLoadingAudio ? 'loading' : ''}`}
              onClick={handleToggleSpeech}
              disabled={isLoadingAudio}
              title={
                isLoadingAudio
                  ? 'Generating audio...'
                  : isSpeaking
                  ? (language === 'ta' ? 'வாசிப்பதை நிறுத்து' : 'Stop speaking')
                  : (language === 'ta' ? 'பதிலை உரக்க வாசி' : 'Read answer aloud')
              }
              aria-label={isLoadingAudio ? 'Generating audio' : isSpeaking ? 'Stop speaking' : 'Read answer aloud'}
            >
              {isLoadingAudio
                ? <Loader2 size={15} className="spin-icon" />
                : isSpeaking
                ? <VolumeX size={15} />
                : <Volume2 size={15} />
              }
            </button>
          )}
        </div>

        {/* TTS Error Toast */}
        {ttsError && (
          <div className="msg-tts-error-toast" role="alert">
            <span>{ttsError}</span>
            <button
              type="button"
              className="msg-tts-error-close"
              onClick={() => setTtsError(null)}
              aria-label="Dismiss TTS error"
            >
              <X size={12} />
            </button>
          </div>
        )}

        <div className={`msg-bubble-box ${isUser ? 'bubble-user' : 'bubble-assistant'}`}>
          {isUser ? (
            <p className="user-text-content">{body}</p>
          ) : isError ? (
            <div className="error-text-content">
              <p>{body || 'Failed to connect with AgriGuide AI. Please try again.'}</p>
            </div>
          ) : emailPreview ? (
            <div className="email-preview-wrapper">
              {body && (
                <div className="markdown-render-area email-preview-intro">
                  <Markdown remarkPlugins={[remarkGfm]}>{body}</Markdown>
                </div>
              )}

              <div className={`email-preview-card status-${emailPreview.status || 'pending'}`}>
                <div className="email-preview-header">
                  <div className="email-preview-title">
                    <Mail size={16} aria-hidden="true" />
                    <span>Email Preview</span>
                  </div>
                  <span className={`email-status-badge status-${emailPreview.status || 'pending'}`}>
                    {emailPreview.status === 'sending' && <Loader2 size={12} className="spin-icon" />}
                    {emailPreview.status === 'sent' && <CheckCircle2 size={12} />}
                    {emailPreview.status === 'cancelled' && <XCircle size={12} />}
                    {emailPreview.status === 'failed' && <AlertTriangle size={12} />}
                    <span>
                      {emailPreview.status === 'sending'
                        ? 'Sending...'
                        : emailPreview.status === 'sent'
                        ? 'Sent'
                        : emailPreview.status === 'cancelled'
                        ? 'Cancelled'
                        : emailPreview.status === 'failed'
                        ? 'Failed'
                        : 'Awaiting Confirmation'}
                    </span>
                  </span>
                </div>

                <div className="email-preview-fields">
                  {emailPreview.senderEmail && (
                    <div className="email-preview-row">
                      <span className="email-preview-label">From</span>
                      <span className="email-preview-value email-sender-value">{emailPreview.senderEmail}</span>
                    </div>
                  )}

                  {isEditingEmail ? (
                    <>
                      <div className="email-preview-row">
                        <label className="email-preview-label" htmlFor={`edit-to-${emailPreview.draftId}`}>
                          Recipient
                        </label>
                        <input
                          id={`edit-to-${emailPreview.draftId}`}
                          type="email"
                          className="email-edit-input"
                          value={editTo}
                          onChange={(e) => setEditTo(e.target.value)}
                          disabled={isSavingEdit}
                        />
                      </div>
                      <div className="email-preview-row">
                        <label className="email-preview-label" htmlFor={`edit-subj-${emailPreview.draftId}`}>
                          Subject
                        </label>
                        <input
                          id={`edit-subj-${emailPreview.draftId}`}
                          type="text"
                          className="email-edit-input"
                          value={editSubject}
                          onChange={(e) => setEditSubject(e.target.value)}
                          disabled={isSavingEdit}
                        />
                      </div>
                      <div className="email-preview-row email-preview-body-row">
                        <label className="email-preview-label" htmlFor={`edit-body-${emailPreview.draftId}`}>
                          Message
                        </label>
                        <textarea
                          id={`edit-body-${emailPreview.draftId}`}
                          className="email-edit-textarea"
                          rows={6}
                          value={editBody}
                          onChange={(e) => setEditBody(e.target.value)}
                          disabled={isSavingEdit}
                        />
                      </div>
                    </>
                  ) : (
                    <>
                      <div className="email-preview-row">
                        <span className="email-preview-label">Recipient</span>
                        <span className="email-preview-value">{emailPreview.to}</span>
                      </div>
                      <div className="email-preview-row">
                        <span className="email-preview-label">Subject</span>
                        <span className="email-preview-value">{emailPreview.subject}</span>
                      </div>
                      <div className="email-preview-row email-preview-body-row">
                        <span className="email-preview-label">Message</span>
                        <div className="email-preview-body-text">{emailPreview.body}</div>
                      </div>
                    </>
                  )}
                </div>

                {Array.isArray(emailPreview.sources) && emailPreview.sources.length > 0 && (
                  <div className="email-preview-sources">
                    Grounded using: {emailPreview.sources.join(', ')}
                  </div>
                )}

                {(editError || emailPreview.error) && (
                  <div className="email-preview-error" role="alert">
                    <AlertTriangle size={14} aria-hidden="true" />
                    <span>{editError || emailPreview.error}</span>
                  </div>
                )}

                {(emailPreview.status === 'pending' || emailPreview.status === 'sending') && (
                  <div className="email-preview-actions">
                    {isEditingEmail ? (
                      <>
                        <button
                          type="button"
                          className="email-btn-confirm"
                          disabled={isSavingEdit}
                          onClick={handleSaveEmailEdit}
                        >
                          {isSavingEdit ? (
                            <>
                              <Loader2 size={15} className="spin-icon" />
                              <span>Saving...</span>
                            </>
                          ) : (
                            <>
                              <Save size={15} />
                              <span>Save Changes</span>
                            </>
                          )}
                        </button>
                        <button
                          type="button"
                          className="email-btn-cancel"
                          disabled={isSavingEdit}
                          onClick={() => {
                            setIsEditingEmail(false);
                            setEditError('');
                            setEditTo(emailPreview.to || '');
                            setEditSubject(emailPreview.subject || '');
                            setEditBody(emailPreview.body || '');
                          }}
                        >
                          <X size={15} />
                          <span>Cancel Edit</span>
                        </button>
                      </>
                    ) : (
                      <>
                        <button
                          type="button"
                          className="email-btn-confirm"
                          disabled={emailPreview.status === 'sending'}
                          onClick={() => onConfirmEmail && onConfirmEmail(emailPreview.draftId)}
                        >
                          {emailPreview.status === 'sending' ? (
                            <>
                              <Loader2 size={15} className="spin-icon" />
                              <span>Sending...</span>
                            </>
                          ) : (
                            <>
                              <Send size={15} />
                              <span>Confirm &amp; Send</span>
                            </>
                          )}
                        </button>
                        {emailPreview.status === 'pending' && onEditEmail && (
                          <button
                            type="button"
                            className="email-btn-edit"
                            onClick={() => {
                              setEditTo(emailPreview.to || '');
                              setEditSubject(emailPreview.subject || '');
                              setEditBody(emailPreview.body || '');
                              setEditError('');
                              setIsEditingEmail(true);
                            }}
                          >
                            <Pencil size={14} />
                            <span>Edit</span>
                          </button>
                        )}
                        <button
                          type="button"
                          className="email-btn-cancel"
                          disabled={emailPreview.status === 'sending'}
                          onClick={() => onCancelEmail && onCancelEmail(emailPreview.draftId)}
                        >
                          <X size={15} />
                          <span>Cancel</span>
                        </button>
                      </>
                    )}
                  </div>
                )}
              </div>
            </div>
          ) : (
            <>
              <div className="markdown-render-area">
                <Markdown remarkPlugins={[remarkGfm]}>{body}</Markdown>
              </div>
              {sources && <SourceCard sourceContent={sources} />}
            </>
          )}
        </div>
      </div>
    </div>
  );
}
