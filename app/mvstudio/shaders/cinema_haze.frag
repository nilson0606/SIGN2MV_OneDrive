#version 330
in vec2 uv;
out vec4 frag;

uniform sampler2D weather;
uniform vec2 c0, du, dv;
uniform vec2 keyPos, axis;
uniform vec3 tint;
uniform float t, mag;
uniform int style;

float noise3(vec3 p) {
    float i = floor(p.z);
    float r = fract(p.z);
    r = r * r * (3.0 - 2.0 * r);
    vec2 a = (p.xy + vec2(39.0, 93.0) * i) / 256.0;
    return mix(textureLod(weather, a, 0.0).r, textureLod(weather, a + vec2(39.0, 93.0) / 256.0, 0.0).r, r);
}

void main() {
    if (mag <= 0.0001) {
        frag = vec4(0.0, 0.0, 0.0, 1.0);
        return;
    }
    const vec2 ar = vec2(1.0, 0.5625);
    vec2 q = c0 + uv.x * du + uv.y * dv;
    vec3 ray = vec3((q - 0.5) * ar, 1.0);
    vec3 light = vec3((keyPos - 0.5) * ar, 1.0) * 3.65;
    vec3 dir = normalize(vec3(axis, -0.31));
    vec3 stepv = ray * 0.091;
    vec3 p = ray * (2.43 + 0.045 * textureLod(weather, uv * vec2(2.5, 1.408), 0.0).r);
    float lightSum = 0.0;
    for (int i = 0; i < 22; i++, p += stepv) {
        vec3 delta = p - light;
        float l = dot(dir, delta);
        if (l <= 0.0) continue;
        float width = 0.069 + l * (style == 1 ? 0.338 : 0.403);
        vec3 off = delta - l * dir;
        float rr = dot(off, off) / (width * width);
        if (rr > 5.0) continue;
        vec3 wind = vec3(0.125 * t, -0.08 * t, 0.043 * t);
        vec3 m = p * 2.34 + wind;
        float density = 0.54 + 0.40 * noise3(m) + 0.23 * noise3(2.37 * m);
        float leaf = 1.0;
        if (style == 1) {
            vec3 h = off / (0.044 + l);
            float shade = noise3(vec3(h.xy * 16.0 + vec2(0.088 * t, 0.05 * t), h.z * 1.31 + 0.074 * t));
            leaf = 0.22 + 0.89 * smoothstep(0.25, 0.75, shade);
        }
        float ext = exp(-0.32 * l - 0.128 * (p.z - 2.43));
        lightSum += 0.126 * density * exp(-1.33 * rr) * ext * leaf / (0.28 + 0.67 * l * l);
    }
    vec2 d = (q - keyPos) * ar;
    float halo = 0.26 * exp(-dot(d, d) * 40.0) + 0.26 * exp(-dot(d, d) * 176.0);
    frag = vec4(tint * mag * (lightSum + halo), 1.0);
}
