#version 330
in vec2 uv;
out vec4 frag;

uniform sampler2D plate, glow, field, depthMap;
uniform vec2 c0, du, dv;
uniform vec2 canvasSize;
uniform int cinemaOn, bokehOn, lightOn, parallaxOn, dayStyle, shotId;
uniform vec2 focusPt, secondPt, lightPt, otherPt, parallaxShift;
uniform int autoFocus, authoredSweep;
uniform vec3 headA, headB; // lighting protection only
uniform vec2 sweep; // optical gradient at the two ends of a portrait handoff
uniform float secondZ, entryWeight;
uniform float u, t, actor, rack, warm, focalZ, otherZ, rangeZ, aperture, boost, rays, waterline, vignette;

const vec2 ar = vec2(1.0, 0.5625);

float sq(float a) { return a * a; }
float spot(vec2 a, vec2 b, float w) { vec2 e = (a - b) * ar; return exp(-dot(e, e) / (w * w)); }
float sampleDepth(vec2 p) { return textureLod(depthMap, clamp(p, vec2(0.001), vec2(0.999)), 0.0).r; }
float sampleNoise(vec2 p) { return textureLod(field, p / 256.0, 0.0).r; }

float lightMask(vec2 p, vec3 head, vec2 eyes) {
    if (head.z <= 0.) return 0.;
    vec2 delta = (p - head.xy) * vec2(1.777778, 1.);
    float shape = length(delta / (head.z * vec2(.56, .63)));
    float eye = length((p - eyes) * vec2(1.777778, 1.)) / (.40 * head.z);
    return 1. - smoothstep(.85, 1.48, min(shape, eye));
}

// Disparity is proportional to inverse distance. Apply a single continuous
// depth interval to the whole plate, including props and background detail.
float lensRadius(float z, float a, float b) {
    float distanceZ = max(0., max(min(a,b)-z, z-max(a,b)));
    float coc = max(0., distanceZ/max(.01,rangeZ) - .10);
    return min(boost, aperture * coc * 1.32);
}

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

// #include shot_effects.glsl
void main() {
    vec2 p = c0 + uv.x * du + uv.y * dv;

    // Stage 1 pure GPU motion path (exact bilinear + mipmap sampling)
    if (cinemaOn == 0) {
        frag = vec4(texture(plate, clamp(p, vec2(0.0), vec2(1.0))).rgb, 1.0);
        return;
    }

    if (enabled(BREATH_LENS) && bokehOn != 0) {
        float travel = autoFocus == 2 ? .5+.5*(sweep.x-sweep.y) : autoFocus != 0 ? entryWeight : rack;
        p = mix(p, c0+.5*(du+dv), .014*fx[BREATH_LENS].x*travel);
    }
    if (enabled(TRAVEL)) p = depthTravel(p);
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

    float protect = 0.;
    if((fxFlags|fxFlags2)!=0) {
        vec3 mat=textureLod(people,p,0.).rgb;
        protect=smoothstep(.09,.71,mat.r);
        for(int i=0;i<2;i++) if(fxHead[i].z>0.)
            protect=max(protect,1.-smoothstep(.32,.66,length((p-fxHead[i].xy)*aspect)/fxHead[i].z));
        if (enabled(WATER)||enabled(HEAT_HAZE)||enabled(CLOTH)||enabled(TREE)||enabled(CHEST)||enabled(HAIR))
            p=materialPoint(p,mat,protect);
    }
    float z = mix(sampleDepth(p), textureLod(depthMap, clamp(p, vec2(0.001), vec2(0.999)), 2.15).r, 0.38);

    vec3 c;
    if (bokehOn != 0) {
        float targetZ = focalZ;
        float R;
        if (autoFocus == 0) {
            // Authored racks still control both endpoints and the timing.
            targetZ = mix(focalZ, otherPt.x >= 0. ? otherZ : focalZ, rack);
            R = lensRadius(z, targetZ, targetZ);
            if (authoredSweep != 0) {
                // The director's two distinct subjects share a depth plane.
                // Use the complete field, with overlapping sharpness at crossover.
                vec2 axis = (otherPt-focusPt)*ar;
                float along = dot((p-focusPt)*ar,axis)/max(1e-6,dot(axis,axis));
                float side = smoothstep(0.,1.,along);
                float lateral = mix(smoothstep(.40,1.,rack),smoothstep(.40,1.,1.-rack),side);
                R = min(boost, length(vec2(R, aperture*lateral)));
            }
        } else if (autoFocus == 2) {
            // Portrait handoff: use the complete field between two optical
            // axes. Nothing depends on head dimensions or a body outline.
            vec2 axis = (secondPt-focusPt)*ar;
            float along = dot((p-focusPt)*ar,axis)/max(1e-6,dot(axis,axis));
            float side = smoothstep(0.,1.,along);
            float a = mix(focalZ,secondZ,sweep.x);
            float b = mix(secondZ,focalZ,sweep.y);
            targetZ = .5*(a+b);
            float lateral = aperture*mix(sweep.x,sweep.y,side);
            R = min(boost, length(vec2(lensRadius(z,a,b),lateral)));
        } else {
            float a = mix(focalZ, otherZ, entryWeight);
            float b = mix(secondZ, otherZ, entryWeight);
            targetZ = .5*(a+b);
            R = lensRadius(z,a,b);
            if (autoFocus == 3) R = min(R, 1.15);
        }
        c = twoLayerBokeh(p,z,R,targetZ);
    } else {
        c = texture(plate, clamp(p, vec2(0.0), vec2(1.0))).rgb;
    }

    // Face geometry shields highlights only. It never controls focus.
    float keep = autoFocus != 0 ? max(lightMask(p,headA,focusPt),lightMask(p,headB,secondPt))
        : actor*(1.-smoothstep(.079,.173,length((p-focusPt)*ar)));

    // Dynamic lighting & depth-occluded volumetric haze
    if (lightOn != 0 && rays > 0.001) {
        vec3 unlit = c;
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
            c += vec3(1.0, 0.84, 0.62) * 0.22 * mottled * sun * (0.99 - 0.87 * c);
            beam *= 0.60;
        }
        c += tint * max(0.0, beam) * (0.96 - 0.67 * c);
        c += rad * mix(1.0, 0.12, smoothstep(0.075, 0.81, z)) * (1.0 - keep) * (1.10 - 0.54 * c);
        c += pulsing * rays * tint * (1.0 - 0.92 * c) * (1.0 - keep) * 0.16;

        if (waterline > 0.0 && p.y > waterline) {
            float wet = smoothstep(waterline, waterline + 0.08, p.y) * (1.0 - keep)
                      * (1.0 - smoothstep(0.44, 0.87, z)) * (1.0 - smoothstep(0.01, 0.16, c.r - c.b));
            float lane = exp(-sq((p.x - lightPt.x - 0.2 * direction * (u - 0.5)) / 0.215));
            float shimmer = smoothstep(0.26, 0.67, luma) * sampleNoise(vec2(27.0 * p.x + 0.097 * t, 164.0 * p.y + 0.63 * t));
            c += tint * wet * lane * shimmer * 0.32 * (1.0 - 0.84 * c);
        }
        c = max(c, unlit);
    }

    if((fxFlags|fxFlags2)!=0) c=finishEffects(c,p,z,max(keep,protect));
    if (vignette > 0.0) {
        float edgeAtt = dot((uv - 0.5) * ar, (uv - 0.5) * ar);
        c *= 1.0 - vignette * edgeAtt;
    }

    frag = vec4(clamp(c, 0.0, 1.5), 1.0);
}
