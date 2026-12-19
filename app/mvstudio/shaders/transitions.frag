#version 330
in vec2 uv;
out vec4 frag;

uniform sampler2D texA, texB, texEcho;
uniform vec2 canvasSize;
uniform int transKind;     // -1: none, 0..19: SIGN2MV TRANSITION_KEYS, 20: warmfade, 21: softwipe
uniform float s;           // 0..1 eased transition progress
uniform float signX;

// Dual-screen independent-motion echo overlay uniforms
uniform float echoStrength, echoPeak, echoSide, echoSeam, echoFeather, echoProgress, echoVeil, echoMist;
uniform vec2 echoAnchor;

const float PI = 3.14159265359;
const float BLINDS_N = 10.0;
const float BLUR_MAX_PX = 20.0;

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

vec3 applyTransition() {
    vec3 A = texture(texA, uv).rgb;
    if (transKind < 0 || s <= 0.00001) return A;
    vec3 B = texture(texB, uv).rgb;
    if (s >= 0.99999) return B;

    float w = canvasSize.x;
    float h = canvasSize.y;
    float px = uv.x * w;
    float py = uv.y * h;

    if (transKind == 0) { // fade
        return mix(A, B, s);
    } else if (transKind == 1) { // fadeblack
        return s < 0.5 ? A * (1.0 - 2.0 * s) : B * (2.0 * s - 1.0);
    } else if (transKind == 2) { // fadewhite
        return s < 0.5 ? mix(A, vec3(1.0), 2.0 * s) : mix(vec3(1.0), B, 2.0 * s - 1.0);
    } else if (transKind == 3) { // slideleft
        float off = floor(s * w + 0.5) / w;
        return uv.x < 1.0 - off
            ? texture(texA, vec2(uv.x + off, uv.y)).rgb
            : texture(texB, vec2(uv.x - (1.0 - off), uv.y)).rgb;
    } else if (transKind == 4) { // slideright
        float off = floor(s * w + 0.5) / w;
        return uv.x >= off
            ? texture(texA, vec2(uv.x - off, uv.y)).rgb
            : texture(texB, vec2(uv.x + (1.0 - off), uv.y)).rgb;
    } else if (transKind == 5) { // slideup
        float off = floor(s * h + 0.5) / h;
        return uv.y < 1.0 - off
            ? texture(texA, vec2(uv.x, uv.y + off)).rgb
            : texture(texB, vec2(uv.x, uv.y - (1.0 - off))).rgb;
    } else if (transKind == 6) { // slidedown
        float off = floor(s * h + 0.5) / h;
        return uv.y >= off
            ? texture(texA, vec2(uv.x, uv.y - off)).rgb
            : texture(texB, vec2(uv.x, uv.y + (1.0 - off))).rgb;
    } else if (transKind == 7) { // wipe_lr
        return px < s * w ? B : A;
    } else if (transKind == 8) { // wipe_rl
        return px > (1.0 - s) * w ? B : A;
    } else if (transKind == 9) { // wipe_tb
        return py < s * h ? B : A;
    } else if (transKind == 10) { // circleopen
        float R = length(vec2(w * 0.5, h * 0.5));
        float dist = length(vec2(px - w * 0.5, py - h * 0.5));
        return dist < s * R ? B : A;
    } else if (transKind == 11) { // circleclose
        float R = length(vec2(w * 0.5, h * 0.5));
        float dist = length(vec2(px - w * 0.5, py - h * 0.5));
        return dist >= (1.0 - s) * R ? B : A;
    } else if (transKind == 12) { // zoomin
        float sc = 1.0 + 0.3 * s;
        vec2 pA = (uv - 0.5) / sc + 0.5;
        return mix(texture(texA, pA).rgb, B, s);
    } else if (transKind == 13) { // zoomout
        float sc = 1.3 - 0.3 * s;
        vec2 pB = (uv - 0.5) / sc + 0.5;
        return mix(A, texture(texB, pB).rgb, s);
    } else if (transKind == 14) { // hblinds
        float band = h / BLINDS_N;
        return mod(py, band) < s * band ? B : A;
    } else if (transKind == 15) { // vblinds
        float band = w / BLINDS_N;
        return mod(px, band) < s * band ? B : A;
    } else if (transKind == 16) { // diagonal
        return (uv.x + uv.y) < 2.0 * s ? B : A;
    } else if (transKind == 17) { // radial
        float ang = atan(px - w * 0.5, -(py - h * 0.5));
        float theta = mod(ang, 2.0 * PI) / (2.0 * PI);
        return theta < s ? B : A;
    } else if (transKind == 18) { // dooropen
        float halfW = floor(w * 0.5);
        float off = floor(s * halfW + 0.5);
        if (px < halfW - off) {
            return texture(texA, vec2((px + off) / w, uv.y)).rgb;
        } else if (px >= halfW + off) {
            return texture(texA, vec2((px - off) / w, uv.y)).rgb;
        }
        return B;
    } else if (transKind == 19) { // blur
        float rA = s * BLUR_MAX_PX * (w / 1920.0);
        float rB = (1.0 - s) * BLUR_MAX_PX * (w / 1920.0);
        return mix(blurSample(texA, uv, rA), blurSample(texB, uv, rB), s);
    } else if (transKind == 20) { // cinema warmfade
        float x = signX > 0.0 ? uv.x : 1.0 - uv.x;
        vec3 c = mix(A, B, s);
        float f = sin(PI * s) * exp(-sq((x - 0.29 * uv.y - 1.25 * s + 0.32) / 0.398));
        return c + vec3(0.146, 0.101, 0.072) * f * (1.0 - clamp(c, 0.0, 1.0));
    } else if (transKind == 21) { // cinema softwipe
        float x = signX > 0.0 ? uv.x : 1.0 - uv.x;
        float grain = 0.012 * cos(uv.x * 9.0 + uv.y * 6.0);
        float k = smoothstep(0.04, 0.96, s * 1.82 - 0.82 * x + grain * sin(PI * s));
        return mix(A, B, k);
    }
    return mix(A, B, s);
}

void main() {
    vec3 c = applyTransition();

    // Dual-screen independent-motion echo overlay (cinema mode)
    if (echoStrength > 0.0001) {
        vec3 d = texture(texEcho, uv).rgb;
        float cut = echoSeam + 0.017 * sin(echoProgress * 3.15) - echoSide * 0.035 * (uv.y - 0.41);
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
            vec3 shadow = textureLod(texA, uv, 4.5).rgb;
            vec3 field = mix(c, shadow * (0.54 - 0.235 * face), min(1.0, opacity * 1.45));
            vec3 recolor = clamp((d - 0.025) * vec3(1.09, 1.055, 1.038), 0.0, 1.0);
            float gain = opacity * (1.0 - echoMist * (0.17 - 0.105 * face));
            gain = mix(gain, smoothstep(0.0, 0.63, opacity), face * 0.82);
            vec3 matte = 1.0 - (1.0 - field * (1.0 - 0.46 * gain)) * (1.0 - recolor * gain);
            pair = mix(matte, mix(field, recolor, gain), 0.59);
            reflection *= transparency;
        }
        pair = pair + (1.0 - clamp(pair, 0.0, 1.0)) * reflection * f;
        c = pair;
    }

    frag = vec4(c, 1.0);
}
