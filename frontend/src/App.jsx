import { useState, useRef, useEffect } from "react";

const ROLE_KEY = "deepseek-chat-role";
const DEFAULT_ROLE = "你是一个有帮助的AI助手。";

export default function App() {
  const [messages, setMessages] = useState([]);
  const [input, setInput] = useState("");
  const [loading, setLoading] = useState(false);
  const [role, setRole] = useState(() => localStorage.getItem(ROLE_KEY) || DEFAULT_ROLE);
  const [roleDraft, setRoleDraft] = useState(role);
  const [showRoleEditor, setShowRoleEditor] = useState(false);
  const loadingRef = useRef(false);
  const messagesEndRef = useRef(null);
  const inputRef = useRef(null);

  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages]);

  const saveRole = () => {
    const trimmed = roleDraft.trim();
    const val = trimmed || DEFAULT_ROLE;
    setRole(val);
    localStorage.setItem(ROLE_KEY, val);
    setShowRoleEditor(false);
  };

  const openRoleEditor = () => {
    setRoleDraft(role);
    setShowRoleEditor(true);
  };

  const send = async () => {
    const text = input.trim();
    if (!text || loadingRef.current) return;
    loadingRef.current = true;
    setLoading(true);

    setInput("");

    const userMsg = { role: "user", content: text };
    const aiMsg = { role: "assistant", thinking: "", content: "" };

    setMessages((prev) => [...prev, userMsg, aiMsg]);

    try {
      const apiMessages = [{ role: "system", content: role }];
      for (const m of messages) {
        if (m.content) apiMessages.push({ role: m.role, content: m.content });
      }
      apiMessages.push({ role: "user", content: text });

      const resp = await fetch("/api/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ messages: apiMessages }),
      });

      const reader = resp.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;

        buffer += decoder.decode(value, { stream: true });
        const lines = buffer.split("\n");
        buffer = lines.pop();

        for (const line of lines) {
          if (!line.startsWith("data: ")) continue;
          const data = line.slice(6);
          if (data === "[DONE]") break;

          try {
            const parsed = JSON.parse(data);
            setMessages((prev) => {
              const updated = prev.map((msg, i) => {
                if (i !== prev.length - 1) return msg;
                const last = { ...msg };
                if (parsed.type === "thinking") {
                  last.thinking = (msg.thinking || "") + parsed.content;
                } else if (parsed.type === "content") {
                  last.content = (msg.content || "") + parsed.content;
                }
                return last;
              });
              return updated;
            });
          } catch {
            // skip malformed JSON
          }
        }
      }
    } catch (err) {
      setMessages((prev) => {
        const updated = [...prev];
        const last = { ...updated[updated.length - 1] };
        last.content = `请求失败: ${err.message}`;
        updated[updated.length - 1] = last;
        return updated;
      });
    } finally {
      loadingRef.current = false;
      setLoading(false);
      inputRef.current?.focus();
    }
  };

  const handleKeyDown = (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      send();
    }
  };

  return (
    <div className="app">
      <header className="header">
        <h1>DeepSeek Chat</h1>
        <button className="role-btn" onClick={openRoleEditor} title="编辑角色设定">
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
            <path d="M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2"/>
            <circle cx="12" cy="7" r="4"/>
          </svg>
        </button>
      </header>

      {showRoleEditor && (
        <div className="modal-overlay" onClick={() => setShowRoleEditor(false)}>
          <div className="modal" onClick={(e) => e.stopPropagation()}>
            <div className="modal-header">
              <h2>角色设定</h2>
              <button className="modal-close" onClick={() => setShowRoleEditor(false)}>
                <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round">
                  <line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/>
                </svg>
              </button>
            </div>
            <p className="modal-desc">设定 AI 的角色和行为方式，作为系统提示词在每次对话中发送。</p>
            <textarea
              className="modal-textarea"
              value={roleDraft}
              onChange={(e) => setRoleDraft(e.target.value)}
              placeholder="例如：你是一位专业的Python编程老师，用简洁易懂的方式解答问题。"
              rows={6}
            />
            <div className="modal-actions">
              <button className="modal-btn secondary" onClick={() => setShowRoleEditor(false)}>取消</button>
              <button className="modal-btn primary" onClick={saveRole}>保存</button>
            </div>
          </div>
        </div>
      )}

      <div className="messages">
        {messages.length === 0 && (
          <div className="empty">输入消息开始对话</div>
        )}
        {messages.map((msg, i) => (
          <div key={i} className={`message ${msg.role}`}>
            <div className="avatar">{msg.role === "user" ? "你" : "AI"}</div>
            <div className="bubble">
              {msg.role === "assistant" && msg.thinking && (
                <details className="thinking">
                  <summary>思考过程</summary>
                  <p>{msg.thinking}</p>
                </details>
              )}
              {msg.content && (
                <div className="content">
                  {msg.content}
                </div>
              )}
              {msg.role === "assistant" && !msg.thinking && !msg.content && loading && i === messages.length - 1 && (
                <div className="content">
                  <span className="typing">思考中</span>
                  <span className="cursor" />
                </div>
              )}
            </div>
          </div>
        ))}
        <div ref={messagesEndRef} />
      </div>

      <div className="input-area">
        <textarea
          ref={inputRef}
          value={input}
          onChange={(e) => setInput(e.target.value)}
          onKeyDown={handleKeyDown}
          placeholder="输入消息... (Enter 发送, Shift+Enter 换行)"
          rows={1}
          disabled={loading}
        />
        <button onClick={send} disabled={loading || !input.trim()}>
          {loading ? "发送中" : "发送"}
        </button>
      </div>
    </div>
  );
}
