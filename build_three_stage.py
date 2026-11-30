from pathlib import Path
import json, subprocess, argparse
from video import make_video, write_ass, ass_time, generate_word_poster, generate_vocabulary_end_card
from vocabulary import select_vocabulary, vocabulary_word_indices

ROOT=Path(__file__).resolve().parent; D=ROOT/'data'
parser=argparse.ArgumentParser(); parser.add_argument('--refresh-vocab',action='store_true'); args=parser.parse_args()
words=json.loads((D/'words.json').read_text(encoding='utf-8'))['words']
metadata=json.loads((D/'metadata.json').read_text(encoding='utf-8'))
audio=D/'audio.mp3'; cover=D/'input.png'
intro=D/'1.m4a'; interlude=D/'2.m4a'
for f in (audio,cover,intro,interlude):
    if not f.exists(): raise FileNotFoundError(f)
# Stable set of ten selected words and their Chinese meanings.
print('[Stage 0] AI selects ten vocabulary words and supplies Chinese meanings')
vocab=select_vocabulary(words, str(metadata.get('word','')), refresh=args.refresh_vocab)
print('AI selected words and initial meanings:')
for item in vocab: print(f"  {item['text']} — {item['zh_meaning']}")
print('[Stage 0.5] Generate word card after vocabulary selection')
generate_word_poster((D/'word_card.png').resolve())
indices=vocabulary_word_indices(words,vocab)
if len(indices)<10: raise RuntimeError(f'Only {len(indices)} selected word occurrences mapped')
meaning_by_token={x['text'].casefold():x['zh_meaning'] for x in vocab}
meanings={i:meaning_by_token[str(w['word']).strip().strip('.,!?;:()[]{}\"\'“”‘’').casefold()] for i,w in enumerate(words) if str(w['word']).strip().strip('.,!?;:()[]{}\"\'“”‘’').casefold() in meaning_by_token}
print('[Stage 1] WOD pass trimmed at the final subtitle timestamp; 1.m4a cue; selected words masked')
seg1=D/'stage1.mp4'
# Preserve the original beginning (including the 6.22s lead-in), but remove
# everything after the last timestamped word so the first pass has no tail.
first_pass_end=max(float(w['end']) for w in words)
first_pass_audio=D/'audio_first_pass_trimmed.m4a'
subprocess.run(['ffmpeg','-y','-i',str(audio),'-t',f'{first_pass_end:.3f}','-vn','-c:a','aac','-b:a','192k',str(first_pass_audio)],check=True)
replay_first=min(float(w["start"]) for w in words); replay_last=max(float(w["end"]) for w in words)
replay_duration=replay_last-replay_first; total_progress_duration=first_pass_end+replay_duration
make_video(words,cover,first_pass_audio,seg1,intro_audio=intro,poster_path=D/'word_card.png',progress_phase="mask",progress_total_duration=total_progress_duration,progress_boundary=first_pass_end)
# Stage 2: reuse the exact same generated Word of the Day card shown at Stage 1 opening.
print('[Stage 2] 2.m4a interlude on the same Word of the Day poster')
seg2=D/'stage2.mp4'
dur=float(subprocess.check_output(['ffprobe','-v','error','-show_entries','format=duration','-of','csv=p=0',str(interlude)],text=True).strip())
subprocess.run(['ffmpeg','-y','-loop','1','-framerate','30','-i',str(D/'word_card.png'),'-i',str(interlude),'-filter_complex','[1:a]adelay=1000|1000,apad=pad_dur=1[aout]','-map','0:v','-map','[aout]','-vf','scale=896:1200:force_original_aspect_ratio=decrease,pad=896:1200:(ow-iw)/2:(oh-ih)/2,setsar=1','-r','30','-t',f'{dur+2:.3f}','-c:v','libx264','-preset','medium','-crf','20','-tune','stillimage','-pix_fmt','yuv420p','-c:a','aac','-b:a','192k','-movflags','+faststart',str(seg2)],check=True)
# Stage 3: trim narration to first/last spoken word, shift timestamps, reveal all words,
# underline the ten selected words, and show Chinese meaning while each is spoken.
print('[Stage 3] Trimmed WOD replay with underlined vocabulary and Chinese meanings')
first=min(float(w['start']) for w in words); last=max(float(w['end']) for w in words)
trimmed=D/'audio_replay_trimmed.m4a'
subprocess.run(['ffmpeg','-y','-i',str(audio),'-ss',f'{first:.3f}','-t',f'{last-first:.3f}','-vn','-c:a','aac','-b:a','192k',str(trimmed)],check=True)
replay_words=[]
for w in words:
    nw=dict(w); nw['start']=round(float(w['start'])-first,3); nw['end']=round(float(w['end'])-first,3); replay_words.append(nw)
ass2=D/'captions_replay.ass'
write_ass(replay_words,path=ass2,underline_indices=indices,meanings=meanings,progress_phase="meaning",progress_total_duration=total_progress_duration,progress_offset=first_pass_end,progress_boundary=first_pass_end)
seg3=D/'stage3.mp4'
subprocess.run(['ffmpeg','-y','-loop','1','-framerate','30','-i',str(cover),'-i',str(trimmed),'-filter_complex',f'[0:v]scale=896:1200:force_original_aspect_ratio=decrease,pad=896:1200:(ow-iw)/2:(oh-ih)/2,setsar=1,ass={ass2}[v]','-map','[v]','-map','1:a','-t',f'{last-first:.3f}','-r','30','-c:v','libx264','-preset','medium','-crf','20','-tune','stillimage','-pix_fmt','yuv420p','-c:a','aac','-b:a','192k','-shortest','-movflags','+faststart',str(seg3)],check=True)
# Stage 4: show all ten selected words with their AI Chinese meanings for 3 seconds.
print('[Stage 4] Three-second bilingual vocabulary recap on data/bg.png')
end_card=D/'vocabulary_end_card.png'
generate_vocabulary_end_card(vocab, D/'bg.png', end_card)
seg4=D/'stage4.mp4'
subprocess.run(['ffmpeg','-y','-loop','1','-framerate','30','-i',str(end_card),'-t','3.000','-an','-vf','scale=896:1200:force_original_aspect_ratio=decrease,pad=896:1200:(ow-iw)/2:(oh-ih)/2,setsar=1','-r','30','-c:v','libx264','-preset','medium','-crf','20','-tune','stillimage','-pix_fmt','yuv420p','-movflags','+faststart',str(seg4)],check=True)
# Join the four self-contained segments without re-encoding.
concat=D/'concat_list.txt'
concat.write_text("file 'stage1.mp4'\nfile 'stage2.mp4'\nfile 'stage3.mp4'\nfile 'stage4.mp4'\n",encoding='utf-8')
out=D/'wod_video.mp4'
subprocess.run(['ffmpeg','-y','-f','concat','-safe','0','-i',str(concat),'-c','copy','-movflags','+faststart',str(out)],check=True)
print('\nSELECTED VOCABULARY')
for x in vocab: print(f"{x['text']} — {x['zh_meaning']} [{x.get('meaning_source','AI fallback')}]")
print(f'FIRST_PASS_END={first_pass_end:.3f}s; FIRST_PASS={seg1.stat().st_size} bytes; INTERLUDE={dur:.3f}s; REPLAY_TRIM={first:.3f}-{last:.3f}s; VOCAB_RECAP=3.000s')
print(f'OUTPUT={out} SIZE={out.stat().st_size}')
