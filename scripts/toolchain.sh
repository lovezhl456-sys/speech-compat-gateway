# 默认使用当前环境。旧工作区仍可用自带的 JDK 和 Maven。
media_root="${MJSIP_GATEWAY_DIR:-$root/../mjsip-media-gateway}"
if [[ -n "${SPEECH_TOOLCHAIN:-}" ]]; then
  source "$SPEECH_TOOLCHAIN"
elif [[ -f "$media_root/scripts/toolchain.sh" && -z "${JAVA_HOME:-}" && -z "${MAVEN_HOME:-}" ]]; then
  source "$media_root/scripts/toolchain.sh"
fi
if [[ -n "${JAVA_HOME:-}" ]]; then export PATH="$JAVA_HOME/bin:$PATH"; fi
if [[ -n "${MAVEN_HOME:-}" ]]; then export PATH="$MAVEN_HOME/bin:$PATH"; fi
