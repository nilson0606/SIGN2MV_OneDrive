#version 330
in vec2 st;
out vec2 xy;
out float illum;

uniform vec2 origin, eyes, lips, sz;
uniform float s, yaw, brow, pitch, breath, mouth, tense, blink;

float g(vec2 v, vec2 r) {
    v /= r;
    return exp(-dot(v, v));
}

void main() {
    xy = st * sz - origin;
    vec2 q = (xy - eyes) / s;
    vec2 z = (xy - lips) / s;

    float head = g(q - vec2(-25.0 * yaw, 38.0), vec2(178.0, 221.0));
    float chin = g(z - vec2(0.0, 41.0), vec2(52.0, 39.0));
    float bridge = g(q - vec2(18.0 * yaw, 33.0), vec2(26.0, 66.0));
    float nose = g(q - vec2(yaw * 34.0, 78.0), vec2(34.0, 32.0));
    float cheek = g(q - vec2(-58.0 * yaw, 58.0), vec2(64.0, 62.0));

    vec3 point = vec3(q - vec2(-129.0 * yaw, 61.0),
                      116.0 * head + 26.0 * chin + 28.0 * bridge + 35.0 * nose + 12.0 * cheek);
    float tilt = 0.030 * pitch + 0.004 * breath;
    float roll = 0.008 * yaw * pitch;
    point.yz = mat2(cos(tilt), -sin(tilt), sin(tilt), cos(tilt)) * point.yz;
    point.xy = mat2(cos(roll), -sin(roll), sin(roll), cos(roll)) * point.xy;

    vec2 shift = point.xy + vec2(-129.0 * yaw, 61.0) - q;
    shift += breath * vec2(-1.15 * yaw, -2.05) * g(q, vec2(259.0, 305.0));

    vec2 eyebrow = vec2(q.x, q.y + yaw * 0.14 * q.x);
    float l = g(eyebrow - vec2(-36.0, -42.0), vec2(40.0, 24.0));
    float r = g(eyebrow - vec2(36.0, -42.0), vec2(40.0, 24.0));
    shift += vec2(2.05 * (l - r), -2.90 * (l + r)) * brow;
    shift.y += blink * 0.80 * (l + r);

    float a = g(z - vec2(0.0, -11.0), vec2(44.0, 13.0));
    float b = g(z - vec2(0.0, 13.0), vec2(42.0, 14.0));
    float sides = g(vec2(abs(z.x) - 53.0, z.y + 0.08 * yaw * z.x), vec2(24.0, 21.0));
    shift += vec2(2.35 * sign(z.x), -4.10) * sides * max(0.0, mouth);
    shift.y -= 1.60 * cheek * max(0.0, mouth);
    shift.y += max(0.0, -mouth) * (1.45 * a - 2.05 * b + 1.70 * sides - 1.20 * chin);
    shift.y -= tense * 0.45 * cheek;

    illum = 1.0 - 0.028 * brow * g(eyebrow - vec2(1.0, -38.0), vec2(9.0, 21.0))
          + 0.018 * cheek * mouth - 0.010 * pitch * bridge + 0.007 * chin * breath;

    vec2 lim = smoothstep(vec2(0.006), vec2(0.085), min(st, 1.0 - st));
    float radius = length((q - vec2(0.0, 43.0)) / vec2(169.0, 212.0));
    float gate = 1.0 - smoothstep(0.58, 1.0, radius);
    illum = mix(1.0, illum, gate);
    vec2 dest = st + shift * s * lim.x * lim.y * gate / sz;
    gl_Position = vec4(dest * 2.0 - 1.0, 0.0, 1.0);
}
