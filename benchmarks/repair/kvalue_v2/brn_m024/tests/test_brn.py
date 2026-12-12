import pytest  # noqa: F401

import stdnum.kr.brn as brn
from stdnum.exceptions import *  # noqa: F401,F403


def test_case_1():
    assert brn.validate('116-82-00276') == '1168200276'


def test_case_2():
    assert brn.validate('1168200276') == '1168200276'


def test_case_3():
    assert brn.validate(' 116 - 82 - 00276  ') == '1168200276'


def test_case_4():
    with pytest.raises(InvalidLength):
        brn.validate('123456789')


def test_case_5():
    assert brn.format('1348672683') == '134-86-72683'


def test_case_6():
    assert brn.validate('2098206382') == '2098206382'


def test_case_7():
    assert brn.validate('211-86-08983') == '2118608983'


def test_case_8():
    assert brn.validate('317 - 81 - 11175') == '3178111175'


def test_case_9():
    assert brn.validate('220 88 69974') == '2208869974'


def test_case_10():
    assert brn.format('1304717700') == '130-47-17700'


def test_case_11():
    with pytest.raises(InvalidLength):
        brn.validate('80123456785')


def test_case_12():
    with pytest.raises(InvalidFormat):
        brn.validate('FF34567890')


def test_case_13():
    with pytest.raises(InvalidComponent):
        brn.validate('100-86-08983')


def test_case_14():
    with pytest.raises(InvalidComponent):
        brn.validate('211-00-08983')


def test_case_15():
    with pytest.raises(InvalidComponent):
        brn.validate('211-86-00003')


def test_case_16():
    assert brn.is_valid('101-82-13065')


def test_case_17():
    assert brn.is_valid('102-81-03525')


def test_case_18():
    assert brn.is_valid('102-81-42945')


def test_case_19():
    assert brn.is_valid('104-81-25258')


def test_case_20():
    assert brn.is_valid('104-81-36565')


def test_case_21():
    assert brn.is_valid('104-84-03406')


def test_case_22():
    assert brn.is_valid('105-17-41513')


def test_case_23():
    assert brn.is_valid('105-86-61489')


def test_case_24():
    assert brn.is_valid('106-82-07200')


def test_case_25():
    assert brn.is_valid('107-82-09351')


def test_case_26():
    assert brn.is_valid('107-87-13471')


def test_case_27():
    assert brn.is_valid('107-87-70962')


def test_case_28():
    assert brn.is_valid('108-19-83613')


def test_case_29():
    assert brn.is_valid('109-81-33637')


def test_case_30():
    assert brn.is_valid('109-81-39795')


def test_case_31():
    assert brn.is_valid('109-81-62393')


def test_case_32():
    assert brn.is_valid('110-12-39727')


def test_case_33():
    assert brn.is_valid('110-14-16596')


def test_case_34():
    assert brn.is_valid('110-81-05034')


def test_case_35():
    assert brn.is_valid('110-81-07390')


def test_case_36():
    assert brn.is_valid('110-81-40725')


def test_case_37():
    assert brn.is_valid('110-84-02173')


def test_case_38():
    assert brn.is_valid('112-81-30811')


def test_case_39():
    assert brn.is_valid('113-02-43949')


def test_case_40():
    assert brn.is_valid('113-81-92367')


def test_case_41():
    assert brn.is_valid('113-85-26486')


def test_case_42():
    assert brn.is_valid('113-86-21886')


def test_case_43():
    assert brn.is_valid('113-86-38602')


def test_case_44():
    assert brn.is_valid('113-86-46500')


def test_case_45():
    assert brn.is_valid('113-86-60856')


def test_case_46():
    assert brn.is_valid('114-81-44645')


def test_case_47():
    assert brn.is_valid('114-82-62150')


def test_case_48():
    assert brn.is_valid('114-86-00579')


def test_case_49():
    assert brn.is_valid('114-86-04968')


def test_case_50():
    assert brn.is_valid('114-86-61464')


def test_case_51():
    assert brn.is_valid('116-82-00276')


def test_case_52():
    assert brn.is_valid('117-81-77714')


def test_case_53():
    assert brn.is_valid('118-81-09714')


def test_case_54():
    assert brn.is_valid('119-02-43947')


def test_case_55():
    assert brn.is_valid('119-19-96781')


def test_case_56():
    assert brn.is_valid('119-82-08146')


def test_case_57():
    assert brn.is_valid('119-82-63265')


def test_case_58():
    assert brn.is_valid('119-86-44529')


def test_case_59():
    assert brn.is_valid('119-86-79111')


def test_case_60():
    assert brn.is_valid('119-87-08063')


def test_case_61():
    assert brn.is_valid('120-81-57465')


def test_case_62():
    assert brn.is_valid('120-86-39706')


def test_case_63():
    assert brn.is_valid('1208200052')


def test_case_64():
    assert brn.is_valid('121-81-25326')


def test_case_65():
    assert brn.is_valid('121-81-42209')


def test_case_66():
    assert brn.is_valid('121-81-78347')


def test_case_67():
    assert brn.is_valid('122-81-62455')


def test_case_68():
    assert brn.is_valid('124-81-79802')


def test_case_69():
    assert brn.is_valid('124-86-13144')


def test_case_70():
    assert brn.is_valid('124-86-65341')


def test_case_71():
    assert brn.is_valid('124-86-85333')


def test_case_72():
    assert brn.is_valid('127-11-87351')


def test_case_73():
    assert brn.is_valid('128-02-41206')


def test_case_74():
    assert brn.is_valid('128-39-49844')


def test_case_75():
    assert brn.is_valid('128-81-63302')


def test_case_76():
    assert brn.is_valid('128-81-77295')


def test_case_77():
    assert brn.is_valid('129-81-16573')


def test_case_78():
    assert brn.is_valid('129-81-23356')


def test_case_79():
    assert brn.is_valid('129-81-30691')


def test_case_80():
    assert brn.is_valid('129-81-85385')


def test_case_81():
    assert brn.is_valid('129-86-38970')


def test_case_82():
    assert brn.is_valid('129-86-39907')


def test_case_83():
    assert brn.is_valid('130-47-17700')


def test_case_84():
    assert brn.is_valid('130-81-92528')


def test_case_85():
    assert brn.is_valid('130-86-35857')


def test_case_86():
    assert brn.is_valid('130-86-79710')


def test_case_87():
    assert brn.is_valid('130-86-89294')


def test_case_88():
    assert brn.is_valid('131-82-00372')


def test_case_89():
    assert brn.is_valid('131-86-40843')


def test_case_90():
    assert brn.is_valid('132-81-38608')


def test_case_91():
    assert brn.is_valid('132-86-04520')


def test_case_92():
    assert brn.is_valid('133-81-29441')


def test_case_93():
    assert brn.is_valid('133-81-32077')


def test_case_94():
    assert brn.is_valid('133-81-40621')


def test_case_95():
    assert brn.is_valid('134-81-06679')


def test_case_96():
    assert brn.is_valid('134-86-24634')


def test_case_97():
    assert brn.is_valid('134-86-44004')


def test_case_98():
    assert brn.is_valid('134-86-72683')


def test_case_99():
    assert brn.is_valid('135-09-24640')


def test_case_100():
    assert brn.is_valid('135-29-80067')


def test_case_101():
    assert brn.is_valid('135-81-06333')


def test_case_102():
    assert brn.is_valid('137-86-39058')


def test_case_103():
    assert brn.is_valid('138-81-03499')


def test_case_104():
    assert brn.is_valid('138-81-44092')


def test_case_105():
    assert brn.is_valid('138-81-44277')


def test_case_106():
    assert brn.is_valid('140-81-67744')


def test_case_107():
    assert brn.is_valid('141-81-18585')


def test_case_108():
    assert brn.is_valid('143-81-10463')


def test_case_109():
    assert brn.is_valid('144-81-25090')


def test_case_110():
    assert brn.is_valid('148-05-00404')


def test_case_111():
    assert brn.is_valid('156-23-00883')


def test_case_112():
    assert brn.is_valid('169-86-00394')


def test_case_113():
    assert brn.is_valid('183-98-00113')


def test_case_114():
    assert brn.is_valid('187-82-00055')


def test_case_115():
    assert brn.is_valid('193-86-00010')


def test_case_116():
    assert brn.is_valid('201-81-54845')


def test_case_117():
    assert brn.is_valid('201-81-76228')


def test_case_118():
    assert brn.is_valid('201-81-99798')


def test_case_119():
    assert brn.is_valid('201-85-17396')


def test_case_120():
    assert brn.is_valid('201-86-25781')


def test_case_121():
    assert brn.is_valid('202-81-04367')


def test_case_122():
    assert brn.is_valid('202-81-42420')


def test_case_123():
    assert brn.is_valid('204-06-91556')


def test_case_124():
    assert brn.is_valid('204-86-46427')


def test_case_125():
    assert brn.is_valid('205-81-26341')


def test_case_126():
    assert brn.is_valid('206-18-12345')


def test_case_127():
    assert brn.is_valid('206-86-50913')


def test_case_128():
    assert brn.is_valid('208-81-24115')


def test_case_129():
    assert brn.is_valid('209-82-05326')


def test_case_130():
    assert brn.is_valid('209-82-06382')


def test_case_131():
    assert brn.is_valid('211-86-08983')


def test_case_132():
    assert brn.is_valid('211-86-23306')


def test_case_133():
    assert brn.is_valid('211-86-39754')


def test_case_134():
    assert brn.is_valid('211-87-67960')


def test_case_135():
    assert brn.is_valid('214-11-58465')


def test_case_136():
    assert brn.is_valid('214-81-04230')


def test_case_137():
    assert brn.is_valid('214-87-78980')


def test_case_138():
    assert brn.is_valid('214-87-98889')


def test_case_139():
    assert brn.is_valid('214-87-99743')


def test_case_140():
    assert brn.is_valid('214-88-49333')


def test_case_141():
    assert brn.is_valid('214-88-51159')


def test_case_142():
    assert brn.is_valid('215-87-86862')


def test_case_143():
    assert brn.is_valid('217-81-14493')


def test_case_144():
    assert brn.is_valid('219-01-39810')


def test_case_145():
    assert brn.is_valid('220 88 69974')


def test_case_146():
    assert brn.is_valid('220-81-66148')


def test_case_147():
    assert brn.is_valid('220-81-83676')


def test_case_148():
    assert brn.is_valid('220-82-05060')


def test_case_149():
    assert brn.is_valid('220-87-18070')


def test_case_150():
    assert brn.is_valid('220-87-57205')


def test_case_151():
    assert brn.is_valid('220-88-75699')


def test_case_152():
    assert brn.is_valid('220-88-88699')


def test_case_153():
    assert brn.is_valid('221-81-32210')


def test_case_154():
    assert brn.is_valid('221-83-01195')


def test_case_155():
    assert brn.is_valid('222-81-03192')


def test_case_156():
    assert brn.is_valid('224-81-41168')


def test_case_157():
    assert brn.is_valid('231-81-02896')


def test_case_158():
    assert brn.is_valid('275-87-01259')


def test_case_159():
    assert brn.is_valid('279-81-01263')


def test_case_160():
    assert brn.is_valid('280-86-01410')


def test_case_161():
    assert brn.is_valid('301-81-14992')


def test_case_162():
    assert brn.is_valid('301-81-91475')


def test_case_163():
    assert brn.is_valid('301-82-62166')


def test_case_164():
    assert brn.is_valid('301-86-12266')


def test_case_165():
    assert brn.is_valid('303-12-73313')


def test_case_166():
    assert brn.is_valid('303-81-44911')


def test_case_167():
    assert brn.is_valid('303-82-07378')


def test_case_168():
    assert brn.is_valid('305-81-38564')


def test_case_169():
    assert brn.is_valid('305-81-70638')


def test_case_170():
    assert brn.is_valid('305-81-87876')


def test_case_171():
    assert brn.is_valid('306-81-22629')


def test_case_172():
    assert brn.is_valid('306-82-00417')


def test_case_173():
    assert brn.is_valid('308-81-41001')


def test_case_174():
    assert brn.is_valid('311-81-22413')


def test_case_175():
    assert brn.is_valid('312-12-25168')


def test_case_176():
    assert brn.is_valid('312-30-06675')


def test_case_177():
    assert brn.is_valid('312-81-95317')


def test_case_178():
    assert brn.is_valid('314-81-25684')


def test_case_179():
    assert brn.is_valid('314-82-01980')


def test_case_180():
    assert brn.is_valid('314-86-00956')


def test_case_181():
    assert brn.is_valid('314-86-42432')


def test_case_182():
    assert brn.is_valid('314-86-53230')


def test_case_183():
    assert brn.is_valid('314-86-63209')


def test_case_184():
    assert brn.is_valid('317 - 81 - 11175')


def test_case_185():
    assert brn.is_valid('317-81-04543')


def test_case_186():
    assert brn.is_valid('318-81-02096')


def test_case_187():
    assert brn.is_valid('321-81-00982')


def test_case_188():
    assert brn.is_valid('348-13-00692')


def test_case_189():
    assert brn.is_valid('364-81-00669')


def test_case_190():
    assert brn.is_valid('374-81-01516')


def test_case_191():
    assert brn.is_valid('375-10-00859')


def test_case_192():
    assert brn.is_valid('375-88-00519')


def test_case_193():
    assert brn.is_valid('383-37-00143')


def test_case_194():
    assert brn.is_valid('394-92-00410')


def test_case_195():
    assert brn.is_valid('398-85-00113')


def test_case_196():
    assert brn.is_valid('402-82-15272')


def test_case_197():
    assert brn.is_valid('409-86-33769')


def test_case_198():
    assert brn.is_valid('410-25-53731')


def test_case_199():
    assert brn.is_valid('410-82-83844')


def test_case_200():
    assert brn.is_valid('410-86-53770')


def test_case_201():
    assert brn.is_valid('415-06-83258')


def test_case_202():
    assert brn.is_valid('415-81-19511')


def test_case_203():
    assert brn.is_valid('415-82-11025')


def test_case_204():
    assert brn.is_valid('416-81-48042')


def test_case_205():
    assert brn.is_valid('417-85-07912')


def test_case_206():
    assert brn.is_valid('420-87-00883')


def test_case_207():
    assert brn.is_valid('501-26-78904')


def test_case_208():
    assert brn.is_valid('503-86-09407')


def test_case_209():
    assert brn.is_valid('504-81-85233')


def test_case_210():
    assert brn.is_valid('504-85-11802')


def test_case_211():
    assert brn.is_valid('506-82-06755')


def test_case_212():
    assert brn.is_valid('514-81-68599')


def test_case_213():
    assert brn.is_valid('515-04-62016')


def test_case_214():
    assert brn.is_valid('515-05-32580')


def test_case_215():
    assert brn.is_valid('515-07-68272')


def test_case_216():
    assert brn.is_valid('515-81-10315')


def test_case_217():
    assert brn.is_valid('515-81-40648')


def test_case_218():
    assert brn.is_valid('533-85-00526')


def test_case_219():
    assert brn.is_valid('533-87-01306')


def test_case_220():
    assert brn.is_valid('568-41-00305')


def test_case_221():
    assert brn.is_valid('580-21-00836')


def test_case_222():
    assert brn.is_valid('582-90-00497')


def test_case_223():
    assert brn.is_valid('602-81-66559')


def test_case_224():
    assert brn.is_valid('603-81-24270')


def test_case_225():
    assert brn.is_valid('606-81-54507')


def test_case_226():
    assert brn.is_valid('606-86-06989')


def test_case_227():
    assert brn.is_valid('609-81-99124')


def test_case_228():
    assert brn.is_valid('610-09-84339')


def test_case_229():
    assert brn.is_valid('610-81-04971')


def test_case_230():
    assert brn.is_valid('615-82-11718')


def test_case_231():
    assert brn.is_valid('615-86-09068')


def test_case_232():
    assert brn.is_valid('616-24-46281')


def test_case_233():
    assert brn.is_valid('616-25-12643')


def test_case_234():
    assert brn.is_valid('617-86-11575')


def test_case_235():
    assert brn.is_valid('621-15-41743')


def test_case_236():
    assert brn.is_valid('632-11-01006')


def test_case_237():
    assert brn.is_valid('639-86-00985')


def test_case_238():
    assert brn.is_valid('649-82-00117')


def test_case_239():
    assert brn.is_valid('669-81-00996')


def test_case_240():
    assert brn.is_valid('680-87-00210')


def test_case_241():
    assert brn.is_valid('682-85-00885')


def test_case_242():
    assert brn.is_valid('728-86-00316')


def test_case_243():
    assert brn.is_valid('735-85-00501')


def test_case_244():
    assert brn.is_valid('760-06-00079')


def test_case_245():
    assert brn.is_valid('766-88-00563')


def test_case_246():
    assert brn.is_valid('782-86-00130')


def test_case_247():
    assert brn.is_valid('809-81-01574')


def test_case_248():
    assert brn.is_valid('816-81-00840')


def test_case_249():
    assert brn.is_valid('884-17-01026')
