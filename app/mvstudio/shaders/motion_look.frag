#version 330
in vec2 uv;
out vec4 frag;

uniform sampler2D plate, glow, field, depthMap;
uniform vec2 c0, du, dv;
uniform vec2 canvasSize;
uniform int cinemaOn, bokehOn, lightOn, parallaxOn, dayStyle, shotId;
uniform vec2 focusPt, secondPt, lightPt, otherPt, parallaxShift;
uniform float u, t, actor, rack, warm, focalZ, otherZ, rangeZ, aperture, boost, rays, waterline, vignette;

const vec2 ar = vec2(1.0, 0.5625);

float sq(float a) { return a * a; }
float spot(vec2 a, vec2 b, float w) { vec2 e = (a - b) * ar; return exp(-dot(e, e) / (w * w)); }
float sampleDepth(vec2 p) { return textureLod(depthMap, clamp(p, vec2(0.001), vec2(0.999)), 0.0).r; }
float sampleNoise(vec2 p) { return textureLod(field, p / 256.0, 0.0).r; }

vec3 twoLayerBokeh(vec2 p, float z, float R, float targetZ) {
    vec3 src = texture(plate, p).rgb;
    if (R < 0.35) return src;
    vec2 rot = vec2(0.976, 0.216);
    vec3 cFar = vec3(0.0);
    float wFar = 0.0;
    vec3 cNear = vec3(0.0);
    float wNear = 0.0;
    float lod = max(0.0, log2(0.227 * R));
    vec2 invRes = 1.0 / max(canvasSize, vec2(1.0));
    for (int i = 0; i < 23; i++) {
        vec2 pt = clamp(p + rot * sqrt((float(i) + 0.18) / 23.0) * R * invRes, vec2(0.0005), vec2(0.9995));
        float tz = sampleDepth(pt);
        float dz = abs(tz - z);
        vec3 a = textureLod(plate, pt, lod).rgb;
        float hi = 1.0 + 0.80 * smoothstep(0.73, 0.99, a.g);
        // Same-layer and background-safe rejection
        float wf = (1.0 - 0.85 * smoothstep(0.048, 0.165, dz)) * hi;
        cFar += a * a * wf;
        wFar += wf;
        // Soft foreground bleed: allow nearer defocused objects to spill gently over background
        float nearDefocus = smoothstep(targetZ + 0.08, targetZ + 0.30, tz) * smoothstep(0.04, 0.18, tz - z);
        float wn = nearDefocus * 0.55 * hi;
        cNear += a * a * wn;
        wNear += wn;
        rot = mat2(-0.737369, 0.67549, -0.67549, -0.737369) * rot;
    }
    vec3 farCol = wFar > 0.001 ? sqrt(cFar / wFar) : src;
    vec3 res = mix(src, farCol, smoothstep(0.34, 1.12, R));
    if (wNear > 0.01) {
        vec3 nearCol = sqrt(cNear / wNear);
        float nearMix = clamp(wNear / (wNear + wFar * 1.45), 0.0, 0.42) * smoothstep(0.8, 3.0, R);
        res = mix(res, nearCol, nearMix);
    }
    return res;
}

void main() {
    vec2 p = c0 + uv.x * du + uv.y * dv;

    // Stage 1 pure GPU motion path (exact bilinear + mipmap sampling)
    if (cinemaOn == 0) {
        frag = vec4(texture(plate, clamp(p, vec2(0.0), vec2(1.0))).rgb, 1.0);
        return;
    }

    // Restrained 2.5D depth parallax with edge & border safety
    if (parallaxOn != 0 && dot(parallaxShift, parallaxShift) > 1e-9) {
        float zRaw = sampleDepth(p);
        float zSmooth = textureLod(depthMap, clamp(p, vec2(0.001), vec2(0.999)), 2.2).r;
        // Dampen parallax right on steep depth discontinuities to avoid tearing/ghost edges
        float edgeGrad = abs(zRaw - zSmooth);
        float edgeSafe = 1.0 - smoothstep(0.045, 0.16, edgeGrad);
        // Taper near frame boundaries so UV never leaves [0, 1]
        vec2 borderDist = min(p, 1.0 - p);
        float borderSafe = smoothstep(0.0, 0.06, min(borderDist.x, borderDist.y));
        float disp = (zSmooth - 0.50) * edgeSafe * borderSafe;
        vec2 pWarp = clamp(p + parallaxShift * disp, vec2(0.0005), vec2(0.9995));
        // Reject disocclusion pull if target depth jumps sharply behind foreground
        float zCheck = sampleDepth(pWarp);
        float valid = 1.0 - smoothstep(0.14, 0.30, zCheck - zRaw);
        p = mix(p, pWarp, valid);
    }

    float z = mix(sampleDepth(p), textureLod(depthMap, clamp(p, vec2(0.001), vec2(0.999)), 2.15).r, 0.38);

    // Face / subject sharpness protection
    float eyeDist = min(length((p - focusPt) * ar), length((p - secondPt) * ar));
    float face = 1.0 - smoothstep(0.079, 0.173, eyeDist);
    if (actor > 0.5) {
        float portrait = length((p - focusPt - vec2(0.0, 0.053)) * vec2(0.95, 0.41));
        face = max(face, 1.0 - smoothstep(0.078, 0.154, portrait));
    }
    float keep = actor * face;

    vec3 c;
    if (bokehOn != 0) {
        float alt = otherPt.x >= 0.0 ? (1.0 - smoothstep(0.048, 0.162, length((p - otherPt) * ar))) : 0.0;
        float a = max(smoothstep(0.13 * rangeZ, rangeZ, abs(z - focalZ)), alt * 0.82) * (1.0 - 0.98 * face);
        float zOther = otherPt.x >= 0.0 ? otherZ : focalZ;
        float b = max(smoothstep(0.08, 0.36, abs(z - zOther)), face * 0.92) * (1.0 - 0.96 * alt);
        float R = mix(aperture * a, boost * b, rack);
        R *= 1.0 - 0.94 * keep * (1.0 - rack);
        float targetZ = mix(focalZ, zOther, rack);
        c = twoLayerBokeh(p, z, R, targetZ);
    } else {
        c = texture(plate, clamp(p, vec2(0.0), vec2(1.0))).rgb;
    }

    // Dynamic lighting & depth-occluded volumetric haze
    if (lightOn != 0 && rays > 0.001) {
        float luma = dot(c, vec3(0.23, 0.68, 0.09));
        vec3 tint = mix(vec3(0.64, 0.83, 1.0), vec3(1.0, 0.769, 0.47), warm);
        float direction = lightPt.x > 0.5 ? -1.0 : 1.0;
        float angle = (0.31 + 0.12 * sin(float(shotId) * 1.7)) * direction;
        float central = lightPt.x + angle * (p.y - lightPt.y) + direction * (-0.145 + 0.51 * u + 0.045 * sin(float(shotId) + u * 3.0));
        float offset = p.x - central;
        float spear = exp(-sq(offset / 0.147));
        float leaf = sampleNoise(vec2(p.x * 4.0 + 0.31 * t, p.y * 3.0 + 0.15 * t)) * 0.55
                   + sampleNoise(vec2(10.0 * p.x + 0.48 * t, p.y * 7.8 + 0.18 * t)) * 0.29
                   + 0.16 * sampleNoise(p * 23.0 + 0.72 * t);
        float shade = smoothstep(0.22, 0.74, leaf);
        float penumbra = exp(-sq((offset + 0.077) / 0.29));
        float edge = mix(0.48, 1.0, smoothstep(0.02, 0.35, z));
        float gain = rays * (0.17 + 0.83 * edge) * (0.17 + 0.83 * smoothstep(0.12, 0.81, luma)) * (1.0 - 0.81 * keep);
        float beam = gain * (0.24 * spear * (0.52 + 0.71 * shade) + 0.11 * penumbra * (shade - 0.52));
        vec3 rad = texture(glow, uv).rgb;
        float pulsing = spot(p, lightPt, 0.185) * (0.7 + 0.35 * sin(float(shotId) + 4.55 * u));
        if (dayStyle != 0) {
            float spin = 0.13 * u + float(shotId);
            float mottled = smoothstep(0.25, 0.71, shade + 0.08 * sin(12.0 * p.x - 9.0 * p.y + spin));
            float sun = rays * (1.0 - keep) * (0.2 + 0.8 * luma);
            c *= 1.0 - sun * 0.11 * (1.0 - mottled);
            c += vec3(1.0, 0.84, 0.62) * 0.22 * mottled * sun * (0.99 - 0.87 * c);
            beam *= 0.60;
        }
        c *= vec3(1.0) - 0.078 * gain * (1.0 - shade) * (1.0 - spear);
        c += max(vec3(-0.02), tint * beam) * (0.96 - 0.67 * c);
        c += rad * mix(1.0, 0.12, smoothstep(0.075, 0.81, z)) * (1.0 - keep) * (1.10 - 0.54 * c);
        c += pulsing * rays * tint * (1.0 - 0.92 * c) * (1.0 - keep) * 0.16;

        if (waterline > 0.0 && p.y > waterline) {
            float wet = smoothstep(waterline, waterline + 0.08, p.y) * (1.0 - keep)
                      * (1.0 - smoothstep(0.44, 0.87, z)) * (1.0 - smoothstep(0.01, 0.16, c.r - c.b));
            float lane = exp(-sq((p.x - lightPt.x - 0.2 * direction * (u - 0.5)) / 0.215));
            float shimmer = smoothstep(0.26, 0.67, luma) * sampleNoise(vec2(27.0 * p.x + 0.097 * t, 164.0 * p.y + 0.63 * t));
            c += tint * wet * lane * shimmer * 0.32 * (1.0 - 0.84 * c);
        }
    }

    if (vignette > 0.0) {
        float edgeAtt = dot((uv - 0.5) * ar, (uv - 0.5) * ar);
        c *= 1.0 - vignette * edgeAtt;
    }

    frag = vec4(clamp(c, 0.0, 1.5), 1.0);
}
