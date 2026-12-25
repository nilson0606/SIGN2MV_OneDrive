#version 330
in vec2 uv;
out vec4 frag;

uniform sampler2D texA, texB, texEcho;
uniform vec2 canvasSize;
uniform int transKind;     // -1: none, 0..19: SIGN2MV TRANSITION_KEYS, 20: warmfade, 21: softwipe, 22..31: transitions_more.glsl
uniform float s;           // 0..1 eased transition progress
uniform float signX;
uniform float transStrength; // 0..2 (default 1.0)
uniform float transSoftness; // 0..1 (default 0.0)

// Dual-screen independent-motion echo overlay uniforms
uniform float echoStrength, echoPeak, echoSide, echoSeam, echoFeather, echoProgress, echoVeil, echoMist;
uniform vec2 echoAnchor;

const float PI = 3.14159265359;
const float BLINDS_N = 10.0;
const float BLUR_MAX_PX = 20.0;

// #include transitions_more.glsl

float sq(float x) { return x * x; }

vec3 blurSample(sampler2D tex, vec2 p, float radPx) {
    if (radPx < 0.3) return texture(tex, clamp(p, vec2(0.0), vec2(1.0))).rgb;
    vec2 inv = 1.0 / max(canvasSize, vec2(1.0));
    vec3 acc = texture(tex, clamp(p, vec2(0.0), vec2(1.0))).rgb * 0.14;
    float wSum = 0.14;
    float lod = max(0.0, log2(max(1.0, radPx * 0.35)));
    vec2 rot = vec2(1.0, 0.0);
    for (int i = 0; i < 24; i++) {
        float r = sqrt((float(i) + 0.5) / 24.0);
        float w = exp(-2.2 * r * r);
        vec2 pt = clamp(p + rot * (r * radPx) * inv, vec2(0.0), vec2(1.0));
        acc += textureLod(tex, pt, lod).rgb * w;
        wSum += w;
        rot = mat2(-0.737369, 0.67549, -0.67549, -0.737369) * rot;
    }
    return acc / wSum;
}

float softMask(float f, float q, float sf, float widthScale, bool inclEq) {
    if (sf < 0.0001) {
        return inclEq ? (f <= q ? 1.0 : 0.0) : (f < q ? 1.0 : 0.0);
    }
    float fw = max(0.0001, widthScale * sf);
    float edge = q * (1.0 + 2.0 * fw) - fw;
    return 1.0 - smoothstep(edge - fw, edge + fw, f);
}

vec3 applyTransition() {
    vec3 A = texture(texA, uv).rgb;
    if (transKind < 0 || s <= 0.00001) return A;
    vec3 B = texture(texB, uv).rgb;
    if (s >= 0.99999) return B;

    float st = clamp(transStrength, 0.0, 2.0);
    float sf = clamp(transSoftness, 0.0, 1.0);
    float w = canvasSize.x;
    float h = canvasSize.y;
    if (transKind >= 22) {
        return moreTransition(transKind, uv, s, w / h, st, sf);
    }

    float q = tmSoft(s, sf);
    float qs = st > 1.0 ? q + (q * q * (3.0 - 2.0 * q) - q) * (st - 1.0) : q;
    float px = uv.x * w;
    float py = uv.y * h;

    if (transKind == 0) { // fade
        return mix(A, B, qs);
    } else if (transKind == 1 || transKind == 2) { // fadeblack / fadewhite
        vec3 target = transKind == 1 ? vec3(0.0) : vec3(1.0);
        if (abs(st - 1.0) < 0.0001 && sf < 0.0001) {
            return q < 0.5 ? mix(A, target, 2.0 * q) : mix(target, B, 2.0 * q - 1.0);
        }
        float hold = max(0.0, st - 1.0) * 0.25;
        float edge = max(0.05, 0.5 - hold);
        float wLin = clamp((0.5 - abs(q - 0.5)) / edge, 0.0, 1.0);
        float wSm = wLin * wLin * (3.0 - 2.0 * wLin);
        float wf = mix(wLin, wSm, sf);
        vec3 src = q < 0.5 ? A : B;
        vec3 through = mix(src, target, wf);
        if (st < 1.0) return mix(mix(A, B, q), through, st);
        return through;
    } else if (transKind >= 3 && transKind <= 6) { // slides
        vec3 outc;
        vec3 sA, sB;
        float d;
        if (transKind == 3) { // slideleft
            float off = floor(qs * w + 0.5) / w;
            sA = textureLod(texA, clamp(vec2(uv.x + off, uv.y), vec2(0.0), vec2(1.0)), 0.0).rgb;
            sB = textureLod(texB, clamp(vec2(uv.x - (1.0 - off), uv.y), vec2(0.0), vec2(1.0)), 0.0).rgb;
            d = uv.x - (1.0 - off);
        } else if (transKind == 4) { // slideright
            float off = floor(qs * w + 0.5) / w;
            sA = textureLod(texA, clamp(vec2(uv.x - off, uv.y), vec2(0.0), vec2(1.0)), 0.0).rgb;
            sB = textureLod(texB, clamp(vec2(uv.x + (1.0 - off), uv.y), vec2(0.0), vec2(1.0)), 0.0).rgb;
            d = off - uv.x;
        } else if (transKind == 5) { // slideup
            float off = floor(qs * h + 0.5) / h;
            sA = textureLod(texA, clamp(vec2(uv.x, uv.y + off), vec2(0.0), vec2(1.0)), 0.0).rgb;
            sB = textureLod(texB, clamp(vec2(uv.x, uv.y - (1.0 - off)), vec2(0.0), vec2(1.0)), 0.0).rgb;
            d = uv.y - (1.0 - off);
        } else { // slidedown
            float off = floor(qs * h + 0.5) / h;
            sA = textureLod(texA, clamp(vec2(uv.x, uv.y - off), vec2(0.0), vec2(1.0)), 0.0).rgb;
            sB = textureLod(texB, clamp(vec2(uv.x, uv.y + (1.0 - off)), vec2(0.0), vec2(1.0)), 0.0).rgb;
            d = off - uv.y;
        }
        float fw = 0.14 * sf * sin(PI * qs);
        float m = (sf >= 0.0001 && fw > 0.00001) ? smoothstep(-fw, fw, d) : (d >= 0.0 ? 1.0 : 0.0);
        outc = mix(sA, sB, m);
        if (st < 1.0) return mix(mix(A, B, q), outc, st);
        return outc;
    } else if (transKind == 18) { // dooropen
        float halfW = floor(w * 0.5);
        float off = floor(qs * halfW + 0.5) / w;
        float dx = abs(uv.x - 0.5);
        vec3 sA = uv.x < 0.5
            ? textureLod(texA, clamp(vec2(uv.x + off, uv.y), vec2(0.0), vec2(1.0)), 0.0).rgb
            : textureLod(texA, clamp(vec2(uv.x - off, uv.y), vec2(0.0), vec2(1.0)), 0.0).rgb;
        float fw = 0.14 * sf * sin(PI * qs);
        float mA = (sf >= 0.0001 && fw > 0.00001) ? smoothstep(-fw, fw, dx - off) : (dx >= off ? 1.0 : 0.0);
        vec3 outc = mix(B, sA, mA);
        if (st < 1.0) return mix(mix(A, B, q), outc, st);
        return outc;
    } else if (transKind == 12) { // zoomin
        float sc = 1.0 + 0.3 * st * q;
        vec2 pA = (uv - 0.5) / sc + 0.5;
        return mix(texture(texA, pA).rgb, B, q);
    } else if (transKind == 13) { // zoomout
        float sc = 1.0 + 0.3 * st * (1.0 - q);
        vec2 pB = (uv - 0.5) / sc + 0.5;
        return mix(A, texture(texB, pB).rgb, q);
    } else if (transKind == 19) { // blur
        float rad = BLUR_MAX_PX * st * (w / 1920.0);
        float extra = 0.25 * sf * sin(PI * q);
        return mix(blurSample(texA, uv, (q + extra) * rad), blurSample(texB, uv, ((1.0 - q) + extra) * rad), q);
    } else if (transKind == 20) { // cinema warmfade
        float x = signX > 0.0 ? uv.x : 1.0 - uv.x;
        vec3 c = mix(A, B, q);
        float spread = 0.398 * (1.0 + 1.2 * sf);
        float f = sin(PI * q) * exp(-sq((x - 0.29 * uv.y - 1.25 * q + 0.32) / spread));
        return clamp(c + vec3(0.146, 0.101, 0.072) * (st * f) * (1.0 - clamp(c, 0.0, 1.0)), 0.0, 1.0);
    } else if (transKind == 21) { // cinema softwipe
        float x = signX > 0.0 ? uv.x : 1.0 - uv.x;
        float grain = 0.012 * cos(uv.x * 9.0 + uv.y * 6.0) * sin(PI * q) * min(st, 1.5);
        float span = 0.82 / (1.0 + 1.4 * sf);
        float lo = 0.04 + 0.25 * max(0.0, st - 1.0);
        float hi = max(lo + 0.001, 0.96 - 0.25 * max(0.0, st - 1.0));
        float k = smoothstep(lo, hi, q * (1.0 + span) - span * x + grain);
        if (st < 1.0) k = mix(q, k, st);
        return mix(A, B, k);
    }

    float R = length(vec2(w * 0.5, h * 0.5));
    float dist = length(vec2(px - w * 0.5, py - h * 0.5));
    float f = 0.0;
    float wScale = 0.22;
    bool inclEq = false;
    if (transKind == 7) { // wipe_lr
        f = uv.x;
    } else if (transKind == 8) { // wipe_rl
        f = 1.0 - uv.x;
    } else if (transKind == 9) { // wipe_tb
        f = uv.y;
    } else if (transKind == 10) { // circleopen
        f = dist / R;
    } else if (transKind == 11) { // circleclose
        f = 1.0 - dist / R;
        inclEq = true;
    } else if (transKind == 14) { // hblinds
        float band = h / BLINDS_N;
        f = mod(py, band) / band;
        wScale = 0.35;
    } else if (transKind == 15) { // vblinds
        float band = w / BLINDS_N;
        f = mod(px, band) / band;
        wScale = 0.35;
    } else if (transKind == 16) { // diagonal
        f = (uv.x + uv.y) * 0.5;
    } else if (transKind == 17) { // radial
        float ang = atan(px - w * 0.5, -(py - h * 0.5));
        f = mod(ang, 2.0 * PI) / (2.0 * PI);
    } else {
        return mix(A, B, qs);
    }
    float m = softMask(f, qs, sf, wScale, inclEq);
    if (st < 1.0) m = mix(q, m, st);
    return mix(A, B, m);
}

void main() {
    vec3 c = applyTransition();

    // Dual-screen independent-motion echo overlay (cinema mode)
    if (echoStrength > 0.0001) {
        vec3 d = texture(texEcho, uv).rgb;
        float cut = echoSeam - echoSide * 0.035 * (uv.y - 0.41);
        float seam = echoSide * (uv.x - cut);
        float mask = smoothstep(-echoFeather, echoFeather, seam);
        vec2 rel = (uv - echoAnchor) * vec2(1.0, 0.5625);
        float faceSafe = (1.0 - smoothstep(0.121, 0.202, length(rel))) * smoothstep(0.018, 0.074, seam);
        float f = mix(mask * echoStrength, min(1.0, echoStrength / max(echoPeak, 0.001)), faceSafe);
        float val = max(max(c.r, c.g), c.b);
        vec3 reflection = c * smoothstep(0.55, 0.85, val) * 0.28 * exp(-sq(seam / 0.072)) * echoVeil * (1.0 - faceSafe);
        vec3 pair = mix(c, d, f);
        if (echoMist > 0.01) {
            vec2 span = (uv - echoAnchor) / vec2(0.317, 0.434);
            float portrait = (1.0 - smoothstep(0.56, 1.28, length(span))) * (1.0 - smoothstep(0.59, 0.88, uv.y));
            float transparency = mix(1.0, portrait, echoMist);
            float opacity = f * transparency;
            float face = exp(-sq(length(rel) / 0.179));
            float gain = opacity * (1.0 - echoMist * (0.17 - 0.105 * face));
            gain = mix(gain, smoothstep(0.0, 0.63, opacity), face * 0.82);
            pair = mix(c, d, clamp(gain, 0., 1.));
            reflection *= transparency;
        }
        pair = pair + (1.0 - clamp(pair, 0.0, 1.0)) * reflection * f;
        c = pair;
    }

    frag = vec4(c, 1.0);
}
