// Ten more photo transitions (2026-12-24). Three users of the same definitions:
//   - transitions.frag includes this file (GLSL 330, GPU render);
//   - the MV page's live preview compiles it with WebGL 2 (GLSL ES 300), so write only what both accept;
//   - app/mvstudio/transitions_more.py draws the same pictures with numpy for the CPU render.
// Change all of them together (tests/test_mv_transitions_more.py compares them).
// texA / texB: photo before / after, p: 0..1 with the origin at the top left, q: eased progress 0..1.
// textureLod(.., 0.0) on purpose: the scene textures' smaller mip levels are not refreshed for these.

const float TM_PI = 3.14159265359;
const int TM_TAPS = 32;

float tmSq(float x) { return x * x; }
vec3 tmA(vec2 p) { return textureLod(texA, clamp(p, vec2(0.0), vec2(1.0)), 0.0).rgb; }
vec3 tmB(vec2 p) { return textureLod(texB, clamp(p, vec2(0.0), vec2(1.0)), 0.0).rgb; }

// integer hash: the same number on every GPU and in numpy
float tmHash(int x, int y) {
    uint n = uint(x + 1024) * 374761393u + uint(y + 1024) * 668265263u;
    n = (n ^ (n >> 13u)) * 1274126177u;
    n = n ^ (n >> 16u);
    return float(n & 65535u) / 65535.0;
}
float tmNoise(vec2 v) {
    vec2 c = floor(v), f = v - c;
    f = f * f * (3.0 - 2.0 * f);
    int x = int(c.x), y = int(c.y);
    return mix(mix(tmHash(x, y), tmHash(x + 1, y), f.x), mix(tmHash(x, y + 1), tmHash(x + 1, y + 1), f.x), f.y);
}

float tmSoft(float s, float soft) {
    if (soft <= 0.000001) return s;
    float sm = s * s * s * (s * (s * 6.0 - 15.0) + 10.0);
    return s + (sm - s) * soft;
}

vec3 tmWhipPan(vec2 p, float q, float st, float sf) {
    float reach = 0.16 * st * (1.0 + 0.6 * sf) * sin(TM_PI * q);
    vec3 acc = vec3(0.0);
    for (int i = 0; i < TM_TAPS; i++) {
        float x = clamp(p.x + q + reach * ((float(i) + 0.5) / float(TM_TAPS) - 0.5), 0.0, 2.0);
        acc += x < 1.0 ? tmA(vec2(x, p.y)) : tmB(vec2(x - 1.0, p.y));
    }
    return acc / float(TM_TAPS);
}

vec3 tmCrossZoom(vec2 p, float q, float st, float sf) {
    float k = smoothstep(0.3 - 0.18 * sf, 0.7 + 0.18 * sf, q);
    float reach = 0.34 * st * sin(TM_PI * q);
    float zA = 1.0 + 0.8 * st * q;
    float zB = 1.0 + 0.5 * st * (1.0 - q);
    vec2 r = p - 0.5;
    vec3 a = vec3(0.0), b = vec3(0.0);
    for (int i = 0; i < TM_TAPS; i++) {
        float t = 1.0 - reach * (float(i) + 0.5) / float(TM_TAPS);
        if (k < 1.0) a += tmA(0.5 + r * t / zA);
        if (k > 0.0) b += tmB(0.5 + r * t / zB);
    }
    return mix(a, b, k) / float(TM_TAPS);
}

vec3 tmGlitch(vec2 p, float q, float st, float sf) {
    float amp = sin(TM_PI * q) * st;
    float mamp = min(amp, 1.6);
    int tick = int(floor(q * 12.0)), band = int(floor(p.y * 27.0)), wide = int(floor(p.y * 7.0));
    float dx = 0.0;
    if (tmHash(band, tick) < 0.6 * mamp) dx += (tmHash(band + 57, tick) - 0.5) * 0.24 * amp;
    if (tmHash(wide + 211, tick) < 0.5 * mamp) dx += (tmHash(wide + 307, tick) - 0.5) * 0.16 * amp;
    float split = 0.014 * amp;
    bool next = tmHash(band + 113, tick) < smoothstep(0.12, 0.88, q);
    vec2 g = vec2(p.x + dx, p.y), side = vec2(split, 0.0);
    vec3 l = next ? tmB(g + side) : tmA(g + side);
    vec3 m = next ? tmB(g) : tmA(g);
    vec3 r = next ? tmB(g - side) : tmA(g - side);
    vec3 outc = vec3(l.r, m.g, r.b);
    if (sf > 0.0001) {
        float k = smoothstep(0.0, 1.0, q);
        outc = mix(outc, mix(tmA(p), tmB(p), k), sf * 0.45);
    }
    return outc;
}

vec3 tmRipple(vec2 p, float q, float aspect, float st, float sf) {
    vec2 r = (p - 0.5) * vec2(aspect, 1.0);
    float d = length(r), amp = sin(TM_PI * q) * st, wave = d * 42.0 - q * 26.0;
    vec2 g = p + r / max(d, 0.0001) / vec2(aspect, 1.0) * sin(wave) * 0.026 * amp * smoothstep(0.0, 0.06, d);
    float band = 0.12 + 0.18 * sf;
    float k = smoothstep(d - band, d + band, q * (1.3 + 0.2 * sf) - (0.14 + 0.1 * sf));
    vec3 c = mix(tmA(g), tmB(g), k);
    return clamp(c + cos(wave) * 0.07 * amp * (1.0 - 0.4 * sf), 0.0, 1.0);
}

vec3 tmSwirl(vec2 p, float q, float aspect, float st, float sf) {
    vec2 r = (p - 0.5) * vec2(aspect, 1.0);
    float turn = 6.0 * st * sin(TM_PI * q) * tmSq(max(0.0, 1.0 - length(r) / 1.02));
    float co = cos(turn), si = sin(turn);
    vec2 g = vec2(co * r.x - si * r.y, si * r.x + co * r.y) / vec2(aspect, 1.0) + 0.5;
    return mix(tmA(g), tmB(g), smoothstep(0.35 - 0.22 * sf, 0.65 + 0.22 * sf, q));
}

vec3 tmPixelate(vec2 p, float q, float aspect, float st, float sf) {
    float raw = 6.0 * sin(TM_PI * q);
    float steps = raw * sf + min(6.0, ceil(raw)) * (1.0 - sf);
    float size = 0.012 * max(0.0, st) * steps;
    if (size <= 0.00001) return q < 0.5 ? tmA(p) : tmB(p);
    vec2 r = (p - 0.5) * vec2(aspect, 1.0);
    vec2 mid = (floor(r / size) + 0.5) * size;
    float k = smoothstep(0.3 - 0.18 * sf, 0.7 + 0.18 * sf, q);
    vec3 acc = vec3(0.0);
    for (int i = 0; i < 4; i++) {
        vec2 o = vec2((i == 0 || i == 2) ? -0.25 : 0.25, i < 2 ? -0.25 : 0.25) * size;
        vec2 g = (mid + o) / vec2(aspect, 1.0) + 0.5;
        acc += mix(tmA(g), tmB(g), k);
    }
    return acc * 0.25;
}

vec3 tmInk(vec2 p, float q, float aspect, float st, float sf) {
    vec2 v = p * vec2(aspect, 1.0);
    float d = length(v - vec2(0.52, 0.62));
    d = min(d, length(v - vec2(1.30, 0.34)) + 0.10);
    d = min(d, length(v - vec2(0.95, 0.90)) + 0.22);
    d = min(d, length(v - vec2(0.16, 0.12)) + 0.26);
    // each octave is turned and pushed about, so the noise cells do not show as squares
    vec2 a = vec2(0.8 * v.x - 0.6 * v.y, 0.6 * v.x + 0.8 * v.y);
    vec2 b = a + 0.16 * vec2(tmNoise(a * 6.0 + 7.0), tmNoise(a * 6.0 + 71.0));
    vec2 c = vec2(0.6 * b.x - 0.8 * b.y, 0.8 * b.x + 0.6 * b.y);
    float n = 0.55 * tmNoise(b * 5.0 + 3.0) + 0.27 * tmNoise(c * 13.0 + 19.0) + 0.12 * tmNoise(b * 29.0 + 47.0) + 0.06 * tmNoise(c * 67.0 + 5.0);
    float nscale = 0.55 * (0.5 + 0.5 * min(st, 2.0));
    float w = q * (1.5 + 0.2 * sf) - clamp(0.95 * d + nscale * (n - 0.3), 0.0, 1.0);
    vec3 wet = mix(tmA(p), vec3(0.055, 0.06, 0.085), 0.92 * min(st, 1.0) * smoothstep(0.0, 0.10 + 0.18 * sf, w));
    return mix(wet, tmB(p), smoothstep(0.16, 0.42 + 0.24 * sf, w));
}

vec3 tmFilmBurn(vec2 p, float q, float aspect, float st, float sf) {
    float amp = sin(TM_PI * q) * st;
    vec2 v = p * vec2(aspect, 1.0);
    float n = tmNoise(vec2(v.x * 1.7 - q * 3.0, v.y * 1.3 + q)) * 0.7 + tmNoise(vec2(v.x * 3.6 + q * 4.0, v.y * 2.9 + 31.0)) * 0.3;
    float side = exp(-tmSq((p.x - 1.25 + 1.5 * q) / (0.42 + 0.36 * sf)));
    float g = clamp(amp * (0.30 + 1.0 * side) * (0.35 + 1.1 * n), 0.0, 1.4);
    vec3 c = mix(tmA(p), tmB(p), smoothstep(0.35 - 0.20 * sf, 0.65 + 0.20 * sf, q + (n - 0.5) * 0.3));
    vec3 light = clamp(vec3(1.0, 0.42, 0.10) * g + vec3(0.30, 0.38, 0.22) * g * g, 0.0, 1.0);
    return 1.0 - (1.0 - c) * (1.0 - light);
}

vec3 tmPageTurn(vec2 p, float q, float aspect, float st, float sf) {
    float R = 0.10 + 0.08 * sf;
    vec2 v = p * vec2(aspect, 1.0), dir = vec2(0.94, 0.34117444), page = vec2(aspect, 1.0);
    float fold = mix(dot(page, dir), -R - 0.001, q);
    float t = dot(v, dir), dx = t - fold;
    vec3 outc;
    bool hit = false;
    if (dx <= R) {
        float arc = dx > 0.0 ? R * asin(min(1.0, dx / R)) : 0.0;
        // the back of the page, curled over
        float back = dx > 0.0 ? fold + TM_PI * R - arc : fold + TM_PI * R - dx;
        vec2 g = v + dir * (back - t);
        if (g.x >= 0.0 && g.y >= 0.0 && g.x <= page.x && g.y <= page.y) {
            float shade = dx > 0.0 ? 1.0 - 0.45 * tmSq(dx / R) : 1.0 - 0.10 * exp(dx / 0.05);
            outc = mix(tmA(g / page), vec3(0.98, 0.96, 0.92), 0.90) * shade;
            hit = true;
        } else if (dx <= 0.0) {
            outc = tmA(p);
            hit = true;
        } else {
            g = v + dir * (fold + arc - t);
            if (g.x >= 0.0 && g.y >= 0.0 && g.x <= page.x && g.y <= page.y) {
                outc = tmA(g / page) * (1.0 - 0.35 * dx / R);
                hit = true;
            }
        }
    }
    if (!hit) {
        float dark = 0.5 * st * exp(-max(0.0, dx - R) / (0.09 + 0.06 * sf)) * min(1.0, min(q, 1.0 - q) * 10.0);
        outc = tmB(p) * clamp(1.0 - dark, 0.0, 1.0);
    }
    if (st < 1.0) return mix(mix(tmA(p), tmB(p), q), outc, st);
    return outc;
}

vec3 tmHeart(vec2 p, float q, float aspect, float st, float sf) {
    float size = max(0.001, 1.35 * pow(q, 1.3));
    vec2 v = vec2((p.x - 0.5) * aspect, 0.5 - p.y) / size;
    float edge = (dot(v, v) - 1.0 - v.y * pow(max(v.x * v.x, 0.0000001), 1.0 / 3.0)) * size * 0.5;
    float ew = 0.003 + 0.06 * sf;
    float k = smoothstep(-ew, ew, edge);
    if (st < 1.0) k = mix(1.0 - q, k, st);
    vec3 c = mix(tmB(p), tmA(p), k);
    float glowW = 0.022 + 0.045 * sf;
    float glow = clamp(0.8 * st * exp(-tmSq(edge / glowW)) * min(1.0, min(q, 1.0 - q) * 8.0), 0.0, 1.0);
    return 1.0 - (1.0 - c) * (1.0 - vec3(1.0, 0.74, 0.80) * glow);
}

vec3 moreTransition(int kind, vec2 p, float s, float aspect, float strength, float softness) {
    if (s <= 0.00001) return tmA(p);
    if (s >= 0.99999) return tmB(p);
    float st = clamp(strength, 0.0, 2.0);
    float sf = clamp(softness, 0.0, 1.0);
    float q = tmSoft(s, sf);
    if (kind == 22) return tmWhipPan(p, q, st, sf);
    if (kind == 23) return tmCrossZoom(p, q, st, sf);
    if (kind == 24) return tmGlitch(p, q, st, sf);
    if (kind == 25) return tmRipple(p, q, aspect, st, sf);
    if (kind == 26) return tmSwirl(p, q, aspect, st, sf);
    if (kind == 27) return tmPixelate(p, q, aspect, st, sf);
    if (kind == 28) return tmInk(p, q, aspect, st, sf);
    if (kind == 29) return tmFilmBurn(p, q, aspect, st, sf);
    if (kind == 30) return tmPageTurn(p, q, aspect, st, sf);
    if (kind == 31) return tmHeart(p, q, aspect, st, sf);
    return mix(tmA(p), tmB(p), q);
}

vec3 moreTransition(int kind, vec2 p, float q, float aspect) {
    return moreTransition(kind, p, q, aspect, 1.0, 0.0);
}
