package com.namma.agent

import com.namma.agent.ui.chat.SpeechInput
import com.namma.agent.ui.chat.SpeechInput.Engine
import org.junit.Assert.assertEquals
import org.junit.Test

/** The dictation mic picks Android's on-device recogniser first, and remembers when it can't. */
class VoiceEngineTest {
    @Test fun onDeviceFirstWhenThePhoneHasIt() {
        assertEquals(Engine.OnDevice, SpeechInput.chooseEngine(36, onDeviceAvailable = true, remembered = ""))
        assertEquals(Engine.OnDevice, SpeechInput.chooseEngine(31, onDeviceAvailable = true, remembered = "ondevice"))
    }

    @Test fun defaultOnOldPhonesOrWhenItFailedBefore() {
        assertEquals(Engine.Default, SpeechInput.chooseEngine(30, onDeviceAvailable = true, remembered = ""))
        assertEquals(Engine.Default, SpeechInput.chooseEngine(36, onDeviceAvailable = false, remembered = ""))
        assertEquals(Engine.Default, SpeechInput.chooseEngine(36, onDeviceAvailable = true, remembered = "default"))
    }
}
