// Live preview of the photo transitions added on 2026-12-24 (whippan ... heart).
// It compiles the render's own shader (app/mvstudio/shaders/transitions_more.glsl, sent by
// /api/mv/transitions) with WebGL 2, so the preview and the finished video show the same picture.
// draw() returns false while the shader is loading or when WebGL 2 is not available: the page cross-fades then.
(() => {
  const VERT = `#version 300 es
void main() { gl_Position = vec4(vec2((gl_VertexID << 1) & 2, gl_VertexID & 2) * 2.0 - 1.0, 0.0, 1.0); }`;
  const HEAD = `#version 300 es
precision highp float; precision highp int; precision highp sampler2D;
uniform sampler2D texA, texB; uniform vec2 canvasSize; uniform int transKind; uniform float s;
uniform float transStrength; uniform float transSoftness;
out vec4 frag;
`;
  const MAIN = `
void main() {
  vec2 p = gl_FragCoord.xy / canvasSize;
  frag = vec4(moreTransition(transKind, vec2(p.x, 1.0 - p.y), s, canvasSize.x / canvasSize.y, transStrength, transSoftness), 1.0);
}`;
  let state = null, info = null, asked = false;
  const canvas = () => document.createElement('canvas');

  function build() {
    const gl = canvas().getContext('webgl2', { alpha: false, antialias: false, preserveDrawingBuffer: true });
    if (!gl) throw new Error('WebGL 2 is not available');
    const prog = gl.createProgram();
    [[gl.VERTEX_SHADER, VERT], [gl.FRAGMENT_SHADER, HEAD + info.glsl + MAIN]].forEach(([type, src]) => {
      const sh = gl.createShader(type); gl.shaderSource(sh, src); gl.compileShader(sh);
      if (!gl.getShaderParameter(sh, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(sh));
      gl.attachShader(prog, sh);
    });
    gl.linkProgram(prog);
    if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(prog));
    gl.useProgram(prog); gl.bindVertexArray(gl.createVertexArray());
    const at = n => gl.getUniformLocation(prog, n);
    const slots = ['texA', 'texB'].map((name, i) => {
      const tex = gl.createTexture();
      gl.activeTexture(gl.TEXTURE0 + i); gl.bindTexture(gl.TEXTURE_2D, tex);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR); gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE); gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
      gl.uniform1i(at(name), i);
      return canvas();
    });
    return { gl, slots, size: at('canvasSize'), kind: at('transKind'), s: at('s'),
             strength: at('transStrength'), softness: at('transSoftness') };
  }

  function load() {
    if (asked) return;
    asked = true;
    fetch('/api/mv/transitions', { cache: 'no-store' }).then(r => r.json()).then(d => { if (d.more && d.glsl) info = d; })
      .catch(() => { setTimeout(() => { asked = false; }, 3000); });   // the server was restarting: ask again
  }

  // paintA / paintB(ctx) draw the photo before / after at W x H
  function draw(ctx, W, H, style, s, paintA, paintB, strength = 1.0, softness = 0.0) {
    load();
    const kind = info ? info.more.indexOf(style) : -1;
    if (kind < 0 || state === false) return false;
    try {
      if (!state || state.gl.isContextLost()) state = build();
      const { gl, slots } = state;
      if (gl.canvas.width !== W || gl.canvas.height !== H) { gl.canvas.width = W; gl.canvas.height = H; }
      [paintA, paintB].forEach((paint, i) => {
        const c = slots[i];
        if (c.width !== W || c.height !== H) { c.width = W; c.height = H; }
        paint(c.getContext('2d'));
        gl.activeTexture(gl.TEXTURE0 + i);
        gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, c);
      });
      gl.viewport(0, 0, W, H);
      gl.uniform2f(state.size, W, H); gl.uniform1i(state.kind, info.first_kind + kind); gl.uniform1f(state.s, s);
      gl.uniform1f(state.strength, Number.isFinite(strength) ? strength : 1.0);
      gl.uniform1f(state.softness, Number.isFinite(softness) ? softness : 0.0);
      gl.drawArrays(gl.TRIANGLES, 0, 3);
      ctx.drawImage(gl.canvas, 0, 0);
      return true;
    } catch (e) {
      console.warn('transition preview:', e);
      state = false;
      return false;
    }
  }
  window.transitionsGL = { load, draw };
})();
