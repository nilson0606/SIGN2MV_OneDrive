#version 330
in vec2 xy;
in float illum;
out vec4 frag;

uniform sampler2D pic;
uniform vec2 origin, sz, gaze, eyes;
uniform float blinkL, blinkR, tense, s;
uniform vec2 leftBound, rightBound, lidRoom;
uniform vec4 topL, botL, topR, botR;
uniform vec3 lidSkinL, lidSkinR;

vec3 src(vec2 p) {
    return textureLod(pic, clamp((p + origin) / sz, vec2(0.0), vec2(1.0)), 0.0).rgb;
}

float sq(float v) { return v * v; }

float spline(vec4 p, float endVal, float u) {
    float a[5] = float[5](p.x, p.y, p.z, p.w, endVal);
    int i = int(clamp(floor(4.0 * u), 0.0, 3.0));
    float f = clamp(4.0 * u - float(i), 0.0, 1.0);
    float x = a[max(i - 1, 0)];
    float y = a[i];
    float z = a[i + 1];
    float w = a[min(i + 2, 4)];
    return y + 0.5 * f * (z - x + f * (2.0 * x - 5.0 * y + 4.0 * z - w + f * (3.0 * (y - z) + w - x)));
}

vec3 eyelid(vec2 p, vec2 bound, vec4 upper, vec4 lower, float shut, float room, vec3 skinTone, vec3 base) {
    float wid = bound.y - bound.x;
    if (wid <= 2.0 || p.x <= bound.x || p.x >= bound.y) return base;
    float u = (p.x - bound.x) / wid;
    float hi = spline(upper, lower.x, u);
    float lo = spline(vec4(upper.x, lower.yzw), lower.x, u);
    // Arched safe ceiling following the natural upper eyelid socket (never a tall rectangle!)
    float arch = sin(3.141593 * u);
    float safeRoom = clamp(room, 7.0 * s, 14.0 * s) * (0.35 + 0.65 * arch);
    float yTop = hi - safeRoom;
    if (p.y <= yTop || p.y >= lo + 10.0 * s) return base;

    float slope = mix(upper.x, lower.x, u);
    float arc = slope + sin(3.141593 * u) * wid * 0.085;
    float closed = mix(mix(hi, lo, 0.88), arc, 0.55);
    float lowered = clamp(tense * 0.065 + gaze.y * 0.85, 0.0, 0.20);
    float cover = mix(lowered, 1.0, shut);

    vec2 ctr = vec2(0.5 * (bound.x + bound.y), slope);
    vec2 rad = vec2(wid * 0.64, max(s * 34.0, wid * 0.68));
    float radius = rad.y * sqrt(max(0.1, 1.0 - sq((p.x - ctr.x) / rad.x)));
    float a = asin(clamp((hi - slope) / radius, -0.99, 0.99));
    float b = asin(clamp((closed - slope) / radius, -0.99, 0.99));
    float lash = slope + radius * sin(mix(a, b, cover));
    float rim = mix(lo, closed, shut);
    float x = p.y - lash;   // < 0 above moving lash line (upper lid), > 0 below lash line (eyeball)
    float h = p.y - rim;    // > 0 below lower lid

    // Spherical eyeball gaze
    vec2 v = (p - ctr) / rad;
    vec3 n = vec3(v, sqrt(max(0.0, 1.0 - dot(v, v))));
    float theta = gaze.y;
    float phi = gaze.x;
    n.yz = mat2(cos(theta), sin(theta), -sin(theta), cos(theta)) * n.yz;
    n.xz = mat2(cos(phi), sin(phi), -sin(phi), cos(phi)) * n.xz;

    vec3 iris = src(ctr + rad * n.xy);
    iris *= 1.0 - 0.22 * cover * exp(-sq(x / (3.4 * s)));
    vec3 bottom = src(vec2(p.x, p.y + (lo - rim) * (1.0 - smoothstep(0.0, 12.0 * s, h))));
    vec3 orb = mix(iris, bottom, smoothstep(-0.8 * s, 0.6 * s, h));

    // Exact brow-anchored real skin stretch (V5):
    // Sample horizontally-filtered clean brow-bone skin strictly ABOVE curled open eyelashes
    // and strictly BELOW the eyebrow, so zero vertical eyelash streaks ever appear while keeping
    // the exact real left-to-right lighting gradient of the portrait!
    float frac = clamp((p.y - yTop) / max(1.0, lash - yTop), 0.0, 1.0);
    // Clean skin sample row stays in the top 32% of safeRoom (above all curled lash tips, below eyebrow)
    float cleanY = yTop + min(safeRoom * 0.32, 5.5 * s) * (0.25 + 0.75 * frac);
    vec3 hBlur = (
        src(vec2(p.x - 5.5 * s, cleanY)) * 0.14 +
        src(vec2(p.x - 2.6 * s, cleanY)) * 0.23 +
        src(vec2(p.x,           cleanY)) * 0.26 +
        src(vec2(p.x + 2.6 * s, cleanY)) * 0.23 +
        src(vec2(p.x + 5.5 * s, cleanY)) * 0.14
    );
    // Keep clean skin brighter than any dark lash shadow
    float bLuma = dot(hBlur, vec3(0.299, 0.587, 0.114));
    float sLuma = dot(skinTone, vec3(0.299, 0.587, 0.114));
    vec3 lidTex = mix(hBlur, max(hBlur, skinTone * 0.96), smoothstep(sLuma * 0.94, sLuma * 0.55, bLuma) * 0.88);
    lidTex = mix(lidTex, skinTone, 0.38 * shut);

    // Subtle spherical eyelid dome lighting matched to orbital socket shadow (never brighter than brow bone)
    float dome = 0.89 + 0.07 * sin(frac * 2.55) - 0.09 * sq(2.0 * u - 1.0) - 0.11 * smoothstep(0.60, 1.0, frac);
    float crease = 1.0 - 0.10 * exp(-sq((frac - 0.22) / 0.12)) * arch;
    vec3 closedLid = lidTex * dome * crease;
    // Seamless arched blend from untouched upper skin into closedLid as cover rises
    float blendIn = smoothstep(0.02, 0.26, frac) * smoothstep(0.0, 0.18, arch) * clamp(cover * 1.15, 0.0, 1.0);
    vec3 lid = mix(base, closedLid, blendIn);

    // Crisp dark closed-eyelash line right at the moving lash edge (x ~ 0)
    float lashLine = exp(-sq((x - 0.20 * s) / (1.50 * s))) * arch;
    vec3 lashCol = skinTone * 0.15 + vec3(0.025, 0.015, 0.014);
    lid = mix(lid, lashCol, lashLine * cover * 0.86);

    vec3 result = mix(lid, orb, smoothstep(0.1 * s, 2.0 * s, x));
    float underShadow = shut * exp(-sq((x - 1.3 * s) / (2.5 * s))) * arch;
    result *= 1.0 - underShadow * 0.20;

    float cornerGate = smoothstep(0.0, 0.16, arch);
    float topGate = smoothstep(yTop, yTop + 3.5 * s, p.y);
    float botGate = 1.0 - smoothstep(lo + 4.0 * s, lo + 10.0 * s, p.y);
    float gate = cornerGate * topGate * botGate * clamp(cover * 9.0 + length(gaze) * 12.0, 0.0, 1.0);
    return mix(base, result, gate);
}

void main() {
    vec2 q = (gl_FragCoord.xy - origin - eyes) / s;
    if (length((q - vec2(0.0, 43.0)) / vec2(169.0, 212.0)) >= 1.0) {
        frag = vec4(texelFetch(pic, ivec2(gl_FragCoord.xy), 0).rgb, 1.0);
        return;
    }
    vec3 c = src(xy);
    if (leftBound.y > leftBound.x + 2.0) {
        c = eyelid(xy, leftBound, topL, botL, blinkL, lidRoom.x, lidSkinL, c);
    }
    if (rightBound.y > rightBound.x + 2.0) {
        c = eyelid(xy, rightBound, topR, botR, blinkR, lidRoom.y, lidSkinR, c);
    }
    frag = vec4(c * illum, 1.0);
}
