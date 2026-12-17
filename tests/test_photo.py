def test_camera_module_imports_without_picamera2():
    import mamaev_watchdog.camera as cam

    assert cam.PiCamera(lux_threshold=5.0)  # constructing must not touch picamera2
