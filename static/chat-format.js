  function esc(s) {
    return (s || '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  }

  function renderText(text) {
    function inline(value) {
      return esc(value)
        .replace(/`([^`]+)`/g, '<code>$1</code>')
        .replace(/\[([^\]]+)\]\(([^\s)]+)\)/g, (_, label, url) =>
          /^(https?:\/\/|\/(?!\/))/i.test(url) ? `<a href="${url}">${label}</a>` : label)
        .replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
    }
    const lines = String(text || '').replace(/\r\n?/g, '\n').split('\n');
    const out = [];
    let paragraph = [], list = null, code = null;
    const flush = () => {
      if (paragraph.length) { out.push('<p class="reply-p">' + inline(paragraph.join('\n')).replace(/\n/g, '<br>') + '</p>'); paragraph = []; }
    };
    const close = () => { if (list) { out.push(`</${list}>`); list = null; } };
    for (const line of lines) {
      const t = line.trim();
      if (/^```/.test(t)) {
        flush(); close();
        if (code !== null) { out.push('<pre><code>' + esc(code.join('\n')) + '</code></pre>'); code = null; }
        else code = [];
        continue;
      }
      if (code !== null) { code.push(line); continue; }
      if (!t) { flush(); close(); continue; }
      const heading = t.match(/^#{1,6}\s+(.+)$/) || t.match(/^【(.+)】$/);
      if (heading) { flush(); close(); out.push('<div class="reply-h">' + inline(heading[1]) + '</div>'); continue; }
      const item = t.match(/^(?:(\d+)[.)、]\s*|[-*+·•]\s+)(.+)$/);
      if (item) {
        flush(); const kind = item[1] ? 'ol' : 'ul';
        if (list !== kind) { close(); out.push(`<${kind} class="reply-list"${item[1] ? ` start="${Number(item[1])}"` : ''}>`); list = kind; }
        out.push('<li>' + inline(item[2]) + '</li>'); continue;
      }
      close(); paragraph.push(t);
    }
    flush(); close();
    if (code !== null) out.push('<pre><code>' + esc(code.join('\n')) + '</code></pre>');
    return out.join('');
  }
