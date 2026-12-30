# Contributing to GOD'S EYE

Thanks for your interest. The project is being rebuilt from the ground up, so please read the
[README](README.md) and the [roadmap](docs/IMPLEMENTATION_ROADMAP.md) before starting.

## What helps now

- Feedback on the [requirements](docs/PRODUCT_REQUIREMENTS.md) and [architecture](docs/TARGET_ARCHITECTURE.md).
- Experience with real cameras, NVRs and ONVIF devices.
- Security and privacy review.

Please do not send fixes for `app.py`, `Dependencies/` or `deep_sort_pytorch/`. That is the old prototype and it will be removed.

Setup instructions for the new backend will be added here when its code lands.

## Making a change

1. Open an issue first for anything larger than a small fix, so we can agree on the approach.
2. Fork the repository and create a branch.
3. Keep the pull request to one topic and explain why the change is needed.
4. Add tests for new behaviour, and update the documentation it affects.
5. Put `Fixes #<issue number>` in the pull request description. An automated check looks for it.

## Ground rules

- **Never commit** passwords, camera addresses, real footage or model weights.
- **Test only with generated video or cameras you own** or have permission to use.
- **Describe features honestly.** Unfinished work is marked as unfinished, and there are no placeholder results or buttons.
- **No facial recognition, biometric identification or cross-camera identity matching.** Such contributions will be declined.
- **Check licenses** before adding a dependency or model, and mention them in the pull request.

## Reporting problems

Use [GitHub issues](https://github.com/MAVERICK-VF142/TRINETRA/issues/new/choose) for bugs and ideas. Report
security problems privately, as described in [Security and privacy](docs/SECURITY_AND_PRIVACY.md#reporting-a-vulnerability).

Everyone taking part is expected to follow the [Code of Conduct](CODE_OF_CONDUCT.md).

## Contact

Maintainer: Ashutosh Jena, [@MAVERICK-VF142](https://github.com/MAVERICK-VF142)

## License

Contributions are licensed under the [Mozilla Public License 2.0](LICENSE).
