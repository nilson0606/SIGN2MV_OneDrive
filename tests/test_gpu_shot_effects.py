"""Run with the engine Python. No song library or external files required."""
from test_gpu_mv_render import _textured_image, gpu_render
from app.mvstudio import shot_effects
import numpy as np


def test_gpu_fx_frames():
    # Known synthetic landmarks exercise the iris shader without biometric data.
    def eye(x):
        return [x-29, x+29, 330., 321., 318., 321., 330., 338., 342., 338.]
    face = dict(eyes=[960.,330.], lips=[960.,439.], left=eye(906.), right=eye(1014.),
                scale=1., yaw=1., gaze_ok=True, blink_l_ok=True, blink_r_ok=True)
    z = np.tile(np.linspace(.05,.86,480,dtype='f4'),(270,1))
    mat = np.zeros((360,640,3),dtype='uint8')
    mat[30:114,277:306,:2] = 255
    mat[191:296,245:393,::2] = 255
    with gpu_render.GpuFrameSession() as session:
        session.person_maps['p'] = mat
        img = session.upload_plate('p',_textured_image(29))
        depth = session.upload_depth('p',z)

        def render(cues, phase=.48):
            cfg = dict(cinema_on=True, effects=cues, fx_map='p', fx_heads=[(.5,.305,.31)],
                       bokeh_on=True, aperture=0., rack=dict(reverse=True), waterline=.55)
            session.render_scene_slot(0,img,depth,((0.,0.),(1.,0.),(0.,1.)),cinema_cfg=cfg,
                                      u=phase,t=6*phase,micro_faces=[face],micro_sec=6*phase,micro_total=6.)
            assert session.ctx.error == 'GL_NO_ERROR'
            return np.frombuffer(session.fb_views[0].read(components=3, alignment=1),np.uint8).reshape(1080,1920,3)

        for name in shot_effects.KEYS:
            spec = dict(amount=.96)
            if name in shot_effects.REGIONS:
                spec['region'] = [.03,.05,.57,.96]
            # Lightning and headlights come and go. Look where they are on screen.
            phase = {'lightning': .23, 'passing_light': .2}.get(name, .48)
            base = render({}, phase)
            new = render({name:spec}, phase)
            assert np.any(new != base), f"No pixel change for {name}"
            if name in shot_effects.REGIONS:
                assert np.array_equal(new[:,1120:],base[:,1120:]), f"Outside source region for {name}"
            for option, value in (('size', 1.7), ('density', 2), ('color', ['#20ff40', '#ff20c0'])):
                if name in getattr(shot_effects, option.upper()):
                    styled = render({name:dict(spec, **{option: value})}, phase)
                    assert np.any(styled != new), f"{option} does nothing for {name}"
                    assert np.array_equal(styled[:,1120:],base[:,1120:]), f"{option} leaves the region for {name}"
            if name in ('hair','breathing'):
                assert np.array_equal(new[307:357,856:1064],base[307:357,856:1064])
            assert np.array_equal(render({name:dict(spec,on=.67)}, phase),base), f"Early start for {name}"
            assert np.array_equal(render({name:spec}, phase),new), f"Nondeterministic frame for {name}"
        assert np.array_equal(render({}, phase),base)


if __name__ == "__main__":
    test_gpu_fx_frames()
    print("GPU 40 effects, region and timing isolation, portrait protection, deterministic frames passed")
