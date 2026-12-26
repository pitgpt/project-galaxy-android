# Lila Desktop avatar research

## Sources and licenses

- [AIRI](https://github.com/moeru-ai/airi) has a [MIT license](https://github.com/moeru-ai/airi/blob/main/LICENSE). Its [Live2D model component](https://github.com/moeru-ai/airi/blob/main/packages/stage-ui-live2d/src/components/scenes/live2d/Model.vue) demonstrates a Pixi-based renderer. The project includes additional dependencies whose licenses must be checked separately.
- [Miru](https://github.com/kiyotakali/Miru) uses Apache-2.0 for its own code. Its [third-party notices](https://github.com/kiyotakali/Miru/blob/main/THIRD_PARTY_NOTICES.md) explicitly exclude Live2D Core and the Hiyori sample from that license.
- [Live2D SDK terms](https://www.live2d.com/en/sdk/license/) and [sample data terms](https://www.live2d.com/en/learn/sample/) apply separately to the runtime and model. Review the applicable terms before downloading, using or distributing them.

## Integration decision

Keep the existing Desktop shell and Core event reducer. Use the AIRI renderer structure as a reference for a future local Cubism renderer. No AIRI code, model, SDK or network service is bundled in this change. If code is copied later, retain the applicable MIT notice and record its upstream revision.

The transparent Windows overlay currently renders an original diagnostic drawing for A0 shell testing. It is not the fixed-appearance Live2D avatar. A licensed runtime and one owner-approved model are still needed for A1, followed by motion, lifecycle and ecosystem acceptance. Core events cannot select files or execute commands.
