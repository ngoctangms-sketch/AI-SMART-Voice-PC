"""Local fixed-text audition tool. Default: generate only; playback/approval are explicit."""
import argparse
import json
import sys
from pathlib import Path
from smart_tv_info import load_config
from smart_tv_voice_profiles import VoiceSelectionManager
from smart_tv_natural_audio import VoicePreview


def main(argv=None):
    parser=argparse.ArgumentParser(description='meo meo G4.8 nghe thử; không bật microphone hoặc mở ứng dụng.')
    mode=parser.add_mutually_exclusive_group()
    mode.add_argument('--voices',action='store_true',help='List documented metadata and availability without network/audio')
    mode.add_argument('--approve',metavar='PREVIEW_ID',help='Save the ACTUAL preview voice after owner listening approval')
    mode.add_argument('--rollback',action='store_true',help='Restore previous voice settings with a backup')
    parser.add_argument('--voice',help='Profile id: legacy-edge, edge-hoaimy, google-vi; FPT profiles require setup')
    parser.add_argument('--sample',type=int,choices=(1,2,3),default=1)
    parser.add_argument('--speed',choices=('slow','normal','fast'),default='normal')
    parser.add_argument('--play',action='store_true',help='Explicitly play fixed sample at <=65%% per-player volume')
    parser.add_argument('--check-player-muted',action='store_true',help='Real player check with per-player volume ZERO')
    parser.add_argument('--heard-and-approve',action='store_true',help='Owner confirms they heard and approved the exact preview')
    args=parser.parse_args(argv)
    if args.play and args.check_player_muted:parser.error('Choose audible preview or muted player check')
    root=Path(__file__).resolve().parent;config=load_config(root/'smart_voice_tv_config.json')
    manager=VoiceSelectionManager(root/'smart_tv_voice_profiles.json',config['tts_voice'],config.get('tts_google_fallback_enabled') is True)
    preview=VoicePreview(manager,root/'voice_previews')
    try:
        if args.voices:result={'selected_profile':manager.profile.id,'voices':manager.catalog()}
        elif args.approve:
            if args.play or args.check_player_muted:raise ValueError('Listen first; approve the exact prior preview id separately')
            preview.approve(args.approve,heard_and_approved=args.heard_and_approve)
            result={'selected_profile':manager.profile.id,'voice_quality_approved':True,'northern_female_voice':'NOT_VERIFIED'}
        elif args.rollback:
            manager.rollback();result={'selected_profile':manager.profile.id,'rollback':'SAVED'}
        else:
            if args.heard_and_approve:raise ValueError('Generate/listen first, then approve the prior preview id')
            receipt=preview.generate(args.voice,args.sample,args.speed)
            if args.play or args.check_player_muted:receipt=preview.play(receipt['id'],muted=args.check_player_muted)
            result={**receipt,'audio_file':str(preview.root/(receipt['id']+'.mp3')),
                'approval_command':'& "'+sys.executable+'" -B -X utf8 "'+str(Path(__file__).resolve())+'" --approve '+receipt['id']+' --heard-and-approve',
                'default_voice_changed':False}
        print(json.dumps(result,ensure_ascii=False,indent=2));return 0
    except (OSError,ValueError,RuntimeError) as exc:
        print('[Nghe thử]: '+str(exc) if isinstance(exc,ValueError) else '[Nghe thử]: Chưa hoàn tất; '+type(exc).__name__+'. Không đổi giọng mặc định.')
        return 1


if __name__=='__main__':raise SystemExit(main())
