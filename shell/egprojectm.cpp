/* Lyrelight's few additions to projectM (MilkDrop), compiled into the same DLL as it. projectM's code is as it was released.
   - GLEW started in the caller's OpenGL context;
   - the picture drawn into the framebuffer Lyrelight gives: projectM 4.1 draws its last step into the window's own framebuffer,
     0, and a Qt widget draws into one of its own, so 0 is taken to mean that one;
   - nothing thrown inside projectM reaches Lyrelight (its C functions let C++ exceptions through, which would end the program):
     a preset that goes wrong is reported, and Lyrelight goes on to another. */
#include <GL/glew.h>
#include <projectM-4/projectM.h>

#define API extern "C" __declspec(dllexport)

static PFNGLBINDFRAMEBUFFERPROC real_bind;
static GLuint target;

static void GLAPIENTRY bind_framebuffer(GLenum what, GLuint fb) { real_bind(what, fb ? fb : target); }

/* in the OpenGL context that's current: 1 if it can draw MilkDrop (OpenGL 3.3), 0 if it can't */
API int eg_pm_gl_init(void) {
    glewExperimental = GL_TRUE;
    GLenum e = glewInit();
    if (e != GLEW_OK || !__glewBindFramebuffer || !GLEW_VERSION_3_3) return 0;
    real_bind = __glewBindFramebuffer;
    __glewBindFramebuffer = bind_framebuffer;
    return 1;
}

/* a picture, into framebuffer fb; 0 if projectM failed on the way */
API int eg_pm_render(projectm_handle pm, unsigned fb) {
    target = fb;
    int ok = 1;
    try {
        projectm_opengl_render_frame(pm);
    } catch (...) {
        ok = 0;
    }
    real_bind(GL_FRAMEBUFFER, fb);
    return ok;
}

/* a preset, from its text; 0 if projectM failed on it (it also tells its "switch failed" callback, for what it caught itself) */
API int eg_pm_load(projectm_handle pm, const char *data, int smooth) {
    try {
        projectm_load_preset_data(pm, data, smooth != 0);
        return 1;
    } catch (...) {
        return 0;
    }
}

/* a new projectM, or NULL */
API projectm_handle eg_pm_create(void) {
    try {
        return projectm_create();
    } catch (...) {
        return nullptr;
    }
}

API void eg_pm_destroy(projectm_handle pm) {
    try {
        projectm_destroy(pm);
    } catch (...) {
    }
}
