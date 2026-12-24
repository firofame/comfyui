# Handover

Only what the code, README and git history can't tell you: options rejected in discussion and never committed, the user's reasons, live state, open items.

## Rejected options

Identity LoRA of one adult, 29 photos, trained 2026-12-23 with ostris ai-toolkit 0.14.6 on an L40S. Scores are the average face match (SFace cosine) over the same 8 new scenes (2 of them full body), one image each; the training photos themselves score 0.83, so treat gaps under about 0.05 as a tie.

| Option | All scenes | Full body | Outcome |
|---|---|---|---|
| Qwen-Image 2.1, LoKr factor 4 | 0.76 | 0.76 | **Chosen** |
| Ideogram 4.6, LoRA rank 32 | 0.79 | 0.72 | Rejected: level with Qwen once one side-view scene is left out, and it needs structured JSON prompts and its weights are gated |
| Qwen-Image 2.1, LoRA rank 32, sigmoid | 0.71 | 0.56 | Rejected: weaker faces in full-body shots |
| MOSS-Image Base, LoKr factor 4 | 0.69 | 0.64 | Rejected; also needs a newer ComfyUI than the cached Modal image had |
| Qwen-Image 2.1, LoRA rank 32, shift | not run | not run | Rejected early: behind sigmoid in the training samples up to step 1500 |
| Z-Image, LoRA rank 32 | not run | not run | Rejected early: well behind both LoKr runs in the training samples |

- **Not a one-variable test**: each model used its own recipe. The Qwen LoRA runs also differed from the LoKr run in optimizer (`adamw8bit`), weight decay (1e-4) and resolutions (no 512), so the gain is not proven to come from LoKr alone.
- **Licence is no reason to prefer Qwen**: Qwen-Image 2.1 (Qwen Research License) needs a separate licence for any commercial use, while Ideogram 4.6 allows some commercial use under US$1M annual revenue. Check both before using pictures commercially.
- **A bigger GPU than the L40S**: training used 22-24 GB at 99-100% load, so more memory would not help. A 24 GB card is too tight. Not benchmarked. Runs cost roughly $1.50-4 each.
- **Discord instead of Telegram for the bot**: Telegram is simpler to set up for a private bot.

## Telegram bot picture style

The user wants pictures that look polished and Instagram-ready. Compared 2026-12-24 on 4 scenes, one seed each, with the LoRA switched off:

- **No style text (before)**: rejected; flat light and stock-photo colours, and the night scene was too dark.
- **Style text only**: much better.
- **Style text plus negative prompt**: chosen; slightly cleaner still.

With the LoRA on, likeness held (see the video section). If it drops, shorten `STYLE` first: without the LoRA it pulled faces towards a "model" look.

## Telegram bot random scenes

The user does not like writing prompts and prefers a button that makes something random, so that is the main way to use the bot. A fixed set of six tappable ideas was replaced by random combinations.

The user asked for an aesthetic expert (2026-12-24); an agent acting as art director reviewed 8 random pictures. What changed, tested with the same seeds:

- **Colour, clothes and place drawn independently**: rejected; the whole outfit took the hijab's colour, and clothes clashed with the place. Now complete outfits are grouped with scenes that suit them, and each scene has its own light and something for the hands to do.
- **"laughing"**: rejected, it gave a wide, shouting mouth. **"full body"** was dropped from random scenes because small faces lose likeness.
- **"dark ... behind", "natural contrast", "flat light" as a negative**: rejected; pictures became moody and the face too dark. Bright wording fixed it.
- Face match: 0.82 before (8 pictures), 0.82 with the dark version (8), 0.84 with the bright version (5). About 5 of the 24 scenes have been looked at in the final version; remove any that keep failing.
- One video with the new `ACTION` (rainy window, holding a mug): natural movement, face match 0.56-0.86 over the clip, lowest while drinking from the mug.

## Telegram bot changes by reply

- **Appending the change to the prompt**: rejected; additions worked, but "red hijab" after "blue hijab" gave a red top. Rewriting the prompt fixed it, in about 1 second, and also took a change written in Malayalam.
- **Rewriting with an outside LLM**: not needed, and it would send private prompts to another service.
- **Weak spot**: removals such as "no book" are only appended, so they may be ignored.

## Telegram bot video

The user wants reels to post on Instagram. Researched and tested 2026-12-24.

- **MiniMax H3**: rejected at first (reopened later the same day, see the next section) although Reddit and Discord (Banodoco, AI Toolkit) rate it best for keeping a face. Its open-weight licence bans using it or showing its videos in the US, UK, EU and South Korea, so posting publicly breaks it, and Modal runs in the US by default. Its paid API would mean uploading private pictures.
- **LTX-2.5 distilled**: chosen. About 32 seconds and 2 cents per 5-second clip on a warm L40S. Its licence and Instagram both want AI videos labelled.
- **Training a video LoRA**: not done yet, see below. Members of the AI Toolkit Discord train LTX on photos alone, so the picture dataset could be reused if faces need to hold better.
- **Slow zooms over still pictures**: offered first, dropped once real video worked.

Face match against the real photos (same scoring as above), 7 clips, one take each:

| Shot | Still | During the clip |
|---|---|---|
| Close or medium, camera still | 0.71-0.86 | mostly 0.65-0.85, lower only while a hand or cup covers the face |
| Full body, walking | 0.77 | 0.60-0.70 |
| Full body at night, camera pushing in | 0.76 | fell to 0.5 and below |

The user then found the face inconsistent (2026-12-24): in a random clip she lifted flowers to her chin and smiled, and ended up looking like someone else. Fixed by pinning the picture as the last frame too, in both passes (as in ComfyUI's first-and-last-frame template), and by asking for a still pose instead of an action:

| Clip | Before, during the clip | After |
|---|---|---|
| Rainy window, same picture | 0.56-0.77 | 0.70-0.85 |
| Lavender field, different picture | 0.63-0.80 | 0.72-0.85 |

- What is left comes mostly from smiling, looking down and closed eyes. A petal also crossed her cheek. `ACTION` was reworded against closed eyes and things in front of her after these runs; that wording has **not been run yet**. Nor has a chosen action ("waves hello") with the pinned last frame.
- **"Chest-up portrait" for videos**: no gain; the 9:16 picture came out waist-up anyway.
- The clip now ends as it starts, so it loops.
- **Next step if faces must hold during bigger movements**: train a video LoRA on the picture dataset, now planned on MiniMax H3 (next section).

So the prompt asks for a nearly still camera. The new picture style did not cost likeness: its 4 test stills averaged 0.78.

## Video LoRA on MiniMax H3 (not trained yet)

On 2026-12-24 the user chose H3 over LTX for a video LoRA of the same person. The videos stay private, so the ban on showing them in some countries matters less. The licence also bans running the model there, so the plan is Modal's `region="ap"` (1.15x price), stopping if it lands in South Korea.

Nothing below has been run here. It comes from a few members of the AI Toolkit Discord and from the ai-toolkit 0.14.6 source.

**Settings to try first**, from a member who reported near-100% likeness after about 50 epochs on 20 photos, without video or audio:

| Setting | Value |
|---|---|
| Model | `minimax_h3_ref2va`, `Comfy-Org/MiniMax-H3` |
| Network | LoKr, factor 4 |
| Optimizer | `automagic3`, learning rate 1e-4, weight decay 1e-4 |
| Timesteps | `sigmoid`, balanced |
| Distillation handling | contrastive guidance, target 3.5, no training adapter |
| Steps | 2000, batch 1 |

- **Our additions, not from that member**: keeping the transformer in int8 (they had its quantization off), 512+768+1024 pixels, and `num_frames: 1` with `auto_frame_count: false` (a guide reports that photos are not found otherwise, though the 0.14.6 source loads them either way).
- **Ref2V, not the first-frame version (`fl2va`)**: the same member saw the face drift when training or rendering with `fl2va`, and none with Ref2V. Ref2V takes the picture as a reference, not as the first frame, so the bot's video workflow would have to change.
- **Reported to go badly**: 300 photos with default settings (likeness only around step 5000, and prompts were then ignored), 200 video clips at 512 pixels (style learned, face not), and 4500-6500 steps with `shift` timesteps (stuck at about 70% likeness).
- **Conflicting advice**: one member says LoKr is bad for H3. Others say one reference photo in Ref2V already gives about 95% likeness, so test that without a LoRA first; it may make training unnecessary.
- **Before switching the bot**: compare face match with the LTX clips above.
- **Blocker**: this month's Modal credit is nearly used up. A new Modal workspace refuses every GPU until a payment card is added, even with free credit, so stay in the one the bot runs in.

## Training settings that won

`network: {type: lokr, lokr_full_rank: true, lokr_factor: 4}`, `optimizer: automagic3`, `lr: 1e-4`, `weight_decay: 2e-4`, `timestep_type: sigmoid`, `content_or_style: balanced`, batch 1, resolutions 512 + 768 + 1024, caption dropout 0.05, 2000 steps, model `Comfy-Org/Qwen-Image-2.1` (arch `qwen_image_2`, `convrot8` for transformer and text encoder). Mostly from [a Reddit post](https://www.reddit.com/r/StableDiffusion/comments/1worox0/); the step count and caption dropout are ours.

- Most of the likeness was there by step 500-1000; later steps mainly helped full-body shots.
- Captions name the trigger, clothing and setting, and leave the face undescribed.
- Test on scenes that are not in the dataset: close-ups looked good in every run and hid the full-body weakness. Side views score low even when they look right.
- To only sample an existing LoRA with ai-toolkit, use `pretrained_lora_path`, `force_first_sample: true` and `steps: 1`. The step count restarts at 0, so a higher value trains again.

## Adding full-body and side-view photos made it worse

Retrained 2026-12-23 with the same settings and only the photos changed: 24 of the 29 kept, 16 added (full body, side views, looking down), 40 in total, about 30% full body. Rejected, and the earlier model stays installed. Scored as above, on the same 8 scenes with two sets of seeds.

| Model | Seed set 1 | Seed set 2 | Full body (1 / 2) |
|---|---|---|---|
| 29 photos | 0.75 | 0.79 | 0.76 / 0.68 |
| 40 photos, final step | 0.69 | 0.67 | 0.60 / 0.31 |

- Steps 1000 and 1500 scored no better. Blind A/B judging agreed with the score: 12 scenes to the old model, 1 to the new, 3 ties, and the old one won all four full-body scenes.
- The new model turned the face away or hid it more often: one full-body picture was from behind, another had the face covered. Likely cause, not proven: many added photos had a turned or lowered face, and the full-body ones had faces only 110-180 px wide.
- Next time, add only a few photos at once, favour ones facing the camera with a large face, and keep profiles rare.
- Always use two seed sets: between them the 29-photo model's average moved by 0.03 and its full-body average by 0.08; the 40-photo model's full-body average moved by 0.29.

### Second try: 5 camera-facing photos added, no better

The same 29 plus only 5 photos facing the camera (34 in total), same settings. A draw, so the 29-photo model stays installed.

| Checkpoint | Seed set 1 | Seed set 2 | Full body (1 / 2) |
|---|---|---|---|
| Final step (2000) | 0.76 | 0.77 | 0.74 / 0.69 |
| Step 1500 | 0.74 | 0.77 | |
| Step 1000 | 0.63 | 0.67 | |

- The owner looked at 14 unlabelled pairs and said both are good enough. The agent's own picks were 8 ties, 7 old, 1 new, but not blind: it recognised old pictures from the round before.
- This fits the guess above that turned and lowered faces did the harm, but the first try also dropped 5 of the 29 photos and added more, so it is not proof.
- Keep 2000 steps: step 1000 was clearly worse here, and no better than the final step in the first try.
- Don't retrain again on photos picked from the same library. The untested next step is a short photo session made for training: full body and side views, sharp, with a large face.
