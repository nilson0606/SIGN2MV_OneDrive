#version 330
in vec2 uv;
out vec4 frag;

uniform sampler2D bgTex, ovA, ovB, karaTex;
uniform float ovBlend;          // 0 = ovA only, 0..1 = crossfade premul ovA -> ovB
uniform int hasOvA, hasOvB, hasKara;
uniform vec4 karaRect;          // normalized (x0, y0, w, h) in 1920x1080 space
uniform int specOn;
uniform vec4 specRect;          // normalized (x0, y0, w, h)
uniform vec3 specColor;
uniform float specBars[60];
uniform float ditherAmp;        // ~1.0/255.0 for triangular 8-bit de-banding
uniform float frameSeed;

float hash12(vec2 p) {
    vec3 p3 = fract(vec3(p.xyx) * 0.1031);
    p3 += dot(p3, p3.yzx + 33.33);
    return fract((p3.x + p3.y) * p3.z);
}

void main() {
    vec3 c = texture(bgTex, uv).rgb;

    // 1. Premultiplied subtitle / title / vignette overlay (exact match to core._compose_transition_fast)
    if (hasOvA != 0 || hasOvB != 0) {
        vec4 a = hasOvA != 0 ? texture(ovA, uv) : vec4(0.0);
        vec4 b = hasOvB != 0 ? texture(ovB, uv) : vec4(0.0);
        vec3 prem = a.rgb * a.a * (1.0 - ovBlend) + b.rgb * b.a * ovBlend;
        float alpha = a.a * (1.0 - ovBlend) + b.a * ovBlend;
        c = c * (1.0 - alpha) + prem;
    }

    // 2. Karaoke gold highlight strip at KARAOKE_STRIP_Y..KARAOKE_STRIP_Y+KARAOKE_STRIP_H
    if (hasKara != 0 && uv.x >= karaRect.x && uv.x <= karaRect.x + karaRect.z
        && uv.y >= karaRect.y && uv.y <= karaRect.y + karaRect.w) {
        vec2 kuv = (uv - karaRect.xy) / karaRect.zw;
        vec4 k = texture(karaTex, kuv);
        c = c * (1.0 - k.a) + k.rgb * k.a;
    }

    // 3. Sharp 60-bar audio spectrum (exact pixel box: x=600..1320, y=992..1064, 12px pitch, 9px bar + 3px gap)
    if (specOn != 0 && uv.x >= specRect.x && uv.x < specRect.x + specRect.z
        && uv.y >= specRect.y && uv.y < specRect.y + specRect.w) {
        vec2 suv = (uv - specRect.xy) / specRect.zw;
        float bx = suv.x * 60.0;
        int idx = clamp(int(floor(bx)), 0, 59);
        float inBar = fract(bx); // 9px bar / 12px pitch = 0.75 width
        if (inBar >= 0.125 && inBar <= 0.875) {
            float barH = clamp(specBars[idx], 0.0, 1.0);
            float yFromBottom = 1.0 - suv.y;
            if (yFromBottom <= barH && barH > 0.02) {
                float glow = 0.86 + 0.14 * (yFromBottom / max(barH, 0.01));
                c = mix(c, specColor * glow, 0.94);
            }
        }
    }

    c = clamp(c, 0.0, 1.0);

    // 4. Subtle triangular-distribution dithering to eliminate 8-bit banding on gradients & night skies
    if (ditherAmp > 0.0) {
        vec2 px = gl_FragCoord.xy + vec2(frameSeed * 17.0, frameSeed * 31.0);
        float tri = (hash12(px) + hash12(px + vec2(13.7, 29.3)) - 1.0) * ditherAmp;
        c = clamp(c + tri, 0.0, 1.0);
    }

    frag = vec4(c, 1.0);
}
