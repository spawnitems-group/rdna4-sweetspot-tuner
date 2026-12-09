"""GLSL compute shaders of the OpenGL tests, shared by autotuner.py (Windows) and autotuner_linux.py (Linux).
v3.5.33: one copy instead of two identical ones (byte-for-byte the same shaders as before)."""

GLSL_INIT_SHADER = b"""#version 430
layout(local_size_x = 256) in;
layout(std430, binding = 0) buffer DataBuf {
    vec4 data[];
};
void main() {
    uint idx = gl_GlobalInvocationID.x;
    uint lane = idx & 1023u;
    float base = 0.5f + float(lane) * 0.00048828125f;
    data[idx] = vec4(base, base * 1.1f, base * 1.2f, base * 1.3f);
}
"""

GLSL_CORE_SHADER = b"""#version 430
layout(local_size_x = 256) in;
layout(std430, binding = 0) buffer DataBuf {
    vec4 data[];
};
shared vec4 s_tile[256];
uniform int u_iters;
uniform float u_gain;
uniform float u_bias;
void main() {
    uint idx = gl_GlobalInvocationID.x;
    uint lid = gl_LocalInvocationID.x;
    // v3.5.7 race fix (GitLab issue #1, reported by Kad-ffs): idx ^ 512 lay in ANOTHER workgroup that writes data[] in
    // the same dispatch -> read/write race -> false \"bit-flips\" on healthy GPUs. idx ^ 128 stays inside this 256-wide
    // workgroup, and every read happens before barrier(), every write after it.
    uint partner = idx ^ 128u;
    vec4 v = data[idx];
    vec4 p = data[partner];
    s_tile[lid] = v + p * 0.0001f;
    barrier();
    vec4 lds_val = s_tile[lid ^ 13u] * 0.0000001f;
    for (int i = 0; i < u_iters; ++i) {
        v = fma(v, vec4(u_gain), vec4(u_bias) + lds_val);
        vec4 r = inversesqrt(abs(v) + vec4(1.0001f));
        v = sin(v) * cos(v) + v + r * 0.00001f;
    }
    data[idx] = v;
}
"""

GLSL_VRAM_BW_SHADER = b"""#version 430
layout(local_size_x = 256) in;
layout(std430, binding = 0) readonly buffer SrcBuf {
    vec4 src_data[];
};
layout(std430, binding = 1) writeonly buffer DstBuf {
    vec4 dst_data[];
};
uniform float u_scale;
void main() {
    uint tid = gl_GlobalInvocationID.x;
    uint step_elems = 2097152u;
    vec4 a0 = src_data[tid];
    vec4 a1 = src_data[tid + step_elems];
    vec4 a2 = src_data[tid + step_elems * 2u];
    vec4 a3 = src_data[tid + step_elems * 3u];
    vec4 a4 = src_data[tid + step_elems * 4u];
    vec4 a5 = src_data[tid + step_elems * 5u];
    vec4 a6 = src_data[tid + step_elems * 6u];
    vec4 a7 = src_data[tid + step_elems * 7u];
    vec4 sum = (a0 + a1) + (a2 + a3) + (a4 + a5) + (a6 + a7);
    dst_data[tid] = sum * u_scale;
    dst_data[tid + step_elems * 4u] = (a0 - a7) * u_scale;
}
"""



GLSL_RT_BVH_SHADER = b"""#version 430
layout(local_size_x = 256) in;
// v3.5.27 race fix (GitLab issue #1, Kad-ffs): ping-pong between separate readonly SrcBuf and writeonly DstBuf.
// In-place data[idx] = vec4(...) had a cross-workgroup data race against neighbour reads data[fetch_idx],
// causing false "Deterministic ALU bit-flip" failures on healthy GPUs at stock settings.
layout(std430, binding = 0) readonly buffer SrcBuf {
    vec4 data[];
};
layout(std430, binding = 1) writeonly buffer DstBuf {
    vec4 dst_data[];
};
uniform int u_bounces;
uniform uint u_seed;

uint wang_hash(uint s) {
    s = (s ^ 61u) ^ (s >> 16u);
    s *= 9u;
    s = s ^ (s >> 4u);
    s *= 0x27d4eb2du;
    s = s ^ (s >> 15u);
    return s;
}

float rand01(inout uint state) {
    state = wang_hash(state);
    return float(state & 0x00FFFFFFu) / 16777216.0f;
}

void main() {
    uint idx = gl_GlobalInvocationID.x;
    uint rng = (idx & 1023u) ^ (u_seed * 747796405u + 2891336453u);
    vec3 ro = vec3(0.0f, 0.0f, -4.5f);
    vec3 rd = normalize(vec3(rand01(rng) * 2.0f - 1.0f, rand01(rng) * 2.0f - 1.0f, 1.5f));
    vec3 acc = vec3(0.0f);
    vec3 throughput = vec3(1.0f);

    for (int b = 0; b < u_bounces; ++b) {
        float t_min = 1e20f;
        vec3 hit_n = vec3(0.0f, 1.0f, 0.0f);
        bool hit = false;
        // 16 procedural spheres + divergent memory fetch to mimic BVH/RT cache thrashing
        for (int s = 0; s < 16; ++s) {
            uint fetch_idx = (idx + uint(s * 997 + b * 31)) & 16777215u;
            vec4 sph = data[fetch_idx];
            vec3 center = vec3(sin(float(s) + sph.x) * 2.2f, cos(float(s) * 1.3f + sph.y) * 2.2f, float(s) * 0.45f);
            float rad = 0.45f + 0.15f * fract(sph.z);
            vec3 oc = ro - center;
            float b_dot = dot(oc, rd);
            float c_dot = dot(oc, oc) - rad * rad;
            float disc = b_dot * b_dot - c_dot;
            if (disc > 0.0f) {
                float t = -b_dot - sqrt(disc);
                if (t > 0.001f && t < t_min) {
                    t_min = t;
                    hit_n = normalize((ro + rd * t) - center);
                    hit = true;
                }
            }
        }
        if (!hit) {
            acc += throughput * vec3(0.15f, 0.25f, 0.45f);
            break;
        }
        ro = ro + rd * t_min + hit_n * 0.002f;
        vec3 rnd_dir = normalize(hit_n + vec3(rand01(rng) - 0.5f, rand01(rng) - 0.5f, rand01(rng) - 0.5f));
        rd = reflect(rd, rnd_dir);
        throughput *= vec3(0.78f, 0.82f, 0.88f);
        acc += throughput * 0.05f;
    }
    dst_data[idx] = vec4(acc, data[idx].w);
}
"""
